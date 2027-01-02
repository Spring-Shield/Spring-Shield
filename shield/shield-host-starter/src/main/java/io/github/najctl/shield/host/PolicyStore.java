package io.github.najctl.shield.host;

import io.github.najctl.shield.engine.Distribution.Registration;
import io.github.najctl.shield.host.RuleWorkflow.Proposal;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.github.najctl.shield.api.Shield.*;
import java.time.Instant;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;
import static io.github.najctl.shield.engine.PolicyEngine.*;

final class PolicyStore {
    record Revision(Rule rule, String reason, String changedAt) {}
    record Event(String service, Context context, Decision result, String recordedAt) {}
    static final String DEFAULT_APPLICATION = "enterprise-it-shield";
    record ServiceKey(String service, String issuedAt, int connectedInstances, String application) {}
    record Application(String application, String issuedAt, int services) {}
    static final long HEARTBEAT_FRESH_MS = 90_000;
    private static final long INVESTIGATION_WAIT_MS = 360_000;
    record Dispatch(String incident, int generation) {}
    record Investigation(String incidentId, String status, com.fasterxml.jackson.databind.JsonNode report,
                         String adminDecision, String adminReason, String decidedAt, String failureReason, Long retryAt) {}
    private final TransactionTemplate tx;
    private final JdbcTemplate db;
    private final ObjectMapper json;

    PolicyStore(JdbcTemplate db, ObjectMapper json, TransactionTemplate tx) throws Exception {
        this.db = db;
        this.tx = tx;
        db.execute("create table if not exists ss_draft (id varchar(36) primary key, payload text not null)");
        db.execute("create table if not exists ss_cap (service varchar(120), instance varchar(120), seen bigint not null, payload text not null, primary key(service,instance))");
        db.execute("create table if not exists ss_service_seen (service varchar(120) primary key, seen bigint not null)");
        db.update("""
            insert into ss_service_seen(service,seen)
            select c.service,max(c.seen) from ss_cap c
            where not exists (select 1 from ss_service_seen s where s.service=c.service) group by c.service
            """);
        this.json = json;
        db.execute("create table if not exists ss_policy (id varchar(120), rev integer, payload text not null, primary key(id,rev))");
        db.execute("create table if not exists ss_service (service varchar(120) primary key, digest varchar(64) not null unique, issued varchar(40) not null)");
        db.execute("create table if not exists ss_application (application varchar(63) primary key,digest varchar(64) unique,issued varchar(40) not null)");
        db.update("insert into ss_application(application,issued) select ?,? where not exists (select 1 from ss_application where application=?)",
            DEFAULT_APPLICATION,Instant.now().toString(),DEFAULT_APPLICATION);
        db.execute("create table if not exists ss_service_owner (service varchar(120) primary key,application varchar(63) not null references ss_application(application))");
        db.update("insert into ss_service_owner(service,application) select s.service,? from ss_service s where not exists (select 1 from ss_service_owner o where o.service=s.service)",DEFAULT_APPLICATION);
        db.execute("create table if not exists ss_service_provisioned (service varchar(120) primary key)");
        db.execute("create table if not exists ss_event (id varchar(36) primary key, created bigint not null, payload text not null)");
        db.execute("alter table ss_event add column if not exists application varchar(63) default 'enterprise-it-shield' not null");
        db.execute("create index if not exists ss_created on ss_event(created)");
        db.execute("alter table ss_event add column if not exists source_service varchar(120)");
        db.execute("alter table ss_event add column if not exists block_decision boolean");
        db.execute("create index if not exists ss_events_by_time on ss_event(created)");
        db.execute("create index if not exists ss_events_by_service on ss_event(source_service,block_decision,created)");
        tx.executeWithoutResult(status -> {
            while (true) {
                var rows=db.queryForList("select id,payload from ss_event where block_decision is null limit 200");
                if(rows.isEmpty())break;
                for(var row:rows) {
                    var event=readEvent((String)row.get("PAYLOAD"));
                    db.update("update ss_event set source_service=?,block_decision=? where id=?",
                        event.service(),"block".equals(event.result().decision()),row.get("ID"));
                }
            }
        });
        db.execute("""
            create table if not exists ss_investigation (
              incident varchar(36) primary key references ss_event(id),
              status varchar(16) not null, report text, admin_decision varchar(16),
              admin_reason varchar(1000), decided_at varchar(40), next_send bigint not null)
            """);
        db.execute("alter table ss_investigation add column if not exists failure_reason varchar(150)");
        db.execute("alter table ss_investigation add column if not exists response_due bigint default 0 not null");
        db.execute("alter table ss_investigation add column if not exists generation integer default 0 not null");
        db.execute("alter table ss_investigation add column if not exists retry_at bigint");
        db.execute("create index if not exists ss_investigation_send on ss_investigation(status,next_send)");
        if (db.queryForObject("select count(*) from ss_policy", Long.class) == 0) {
            try (var in = getClass().getResourceAsStream("/shield-policies.json")) {
                var seed = json.readValue(in, Rule[].class);
                tx.executeWithoutResult(status -> {
                    for (Rule r : seed) add(r, "Initial Enterprise IT policy");
                });
            }
        }
    }

    void heartbeat(String service,Registration reg) {
        tx.executeWithoutResult(status->{
            long now=System.currentTimeMillis();
            db.update("delete from ss_cap where (service=? and instance=?) or seen<?",service,reg.instance(),now-HEARTBEAT_FRESH_MS);
            db.update("insert into ss_cap(service,instance,seen,payload) values(?,?,?,?)",
                service,reg.instance(),now,encode(reg));
            db.update("""
                merge into ss_service_seen s using (values (cast(? as varchar(120)),cast(? as bigint))) data(service,seen)
                on s.service=data.service
                when matched then update set s.seen=greatest(s.seen,data.seen)
                when not matched then insert(service,seen) values(data.service,data.seen)
                """,service,now);
        });
    }

    List<Registration> instances(String service) {
        return db.query("select payload from ss_cap where service=? and seen>=?",
            (rs,i)->read(rs.getString(1),Registration.class),service,System.currentTimeMillis()-HEARTBEAT_FRESH_MS);
    }

    void stage(Proposal draft) {
        db.update("insert into ss_draft(id,payload) values(?,?)",draft.id(),encode(draft));
    }

    Proposal draft(String id) {
        return db.query("select payload from ss_draft where id=?", (rs,i)->read(rs.getString(1),Proposal.class),id)
            .stream().findFirst().orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND,"Unknown or consumed draft"));
    }

    List<Proposal> pending() {
        return db.query("select payload from ss_draft",(rs,i)->read(rs.getString(1),Proposal.class));
    }

    void discard(String id) {
        if(db.update("delete from ss_draft where id=?",id)!=1)
            throw new ResponseStatusException(HttpStatus.CONFLICT,"Draft already handled");
    }

    Rule approve(Proposal proposal) {
        return tx.execute(status->{
            discard(proposal.id());
            return publish(proposal.rule(),proposal.reason());
        });
    }

    private String encode(Object value) {
        try { return json.writeValueAsString(value); }
        catch (Exception e) { throw new IllegalStateException("Cannot serialize Shield record", e); }
    }

    private <T> T read(String data, Class<T> type) {
        try { return json.readValue(data, type); }
        catch (Exception e) { throw new IllegalStateException("Cannot read Shield record", e); }
    }

    private Event readEvent(String data) {
        try {
            var event = json.readTree(data);
            for (var evaluation : event.path("result").path("evaluations")) {
                if (evaluation instanceof ObjectNode stored && !stored.has("request_count_evidence")) {
                    // Events saved before Redis evidence have no measurement.
                    stored.putNull("request_count_evidence");
                }
            }
            return json.treeToValue(event, Event.class);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Cannot read Shield record", e);
        }
    }

    List<Rule> current() {
        return db.query("""
            select p.payload from ss_policy p join
            (select id,max(rev) latest from ss_policy group by id) v
            on p.id=v.id and p.rev=v.latest order by p.id
            """, (rs,i) -> read(rs.getString(1), Revision.class).rule());
    }

    List<Revision> history(String id) {
        return db.query("select payload from ss_policy where id=? order by rev desc",
            (rs,i) -> read(rs.getString(1), Revision.class), id);
    }

    private void add(Rule r, String reason) {
        validate(r);
        db.update("insert into ss_policy(id,rev,payload) values (?,?,?)", r.id(), r.version(),
            encode(new Revision(r, reason, Instant.now().toString())));
    }

    Rule publish(Rule r, String reason) {
        require(reason != null && !reason.isBlank() && reason.length() <= 1000, "Provide a short change reason");
        Integer previous = db.queryForObject("select coalesce(max(rev),0) from ss_policy where id=?", Integer.class, r.id());
        if (previous != r.version()) throw new ResponseStatusException(HttpStatus.CONFLICT, "Version changed");
        Rule next = new Rule(r.id(), previous+1, r.service(), r.action(), r.label(), r.check(), r.enabled(), r.adjustable());
        add(next, reason);
        return next;
    }

    Decision evaluate(String service, Context c, boolean persist) {
        Decision d = decide(service, c, current());
        if (persist) db.update("insert into ss_event(id,created,payload,application,source_service,block_decision) values (?,?,?,?,?,?)",
            d.incidentId(), System.currentTimeMillis(), encode(new Event(service, c, d, Instant.now().toString())),
            owner(service),service,"block".equals(d.decision()));
        return d;
    }

    void observe(String service, io.github.najctl.shield.engine.Distribution.Observation observation) {
        observe(service, observation, false);
    }

    void observe(String service, io.github.najctl.shield.engine.Distribution.Observation observation, boolean investigate) {
        Context c=observation.context();
        validateContext(service,c);
        Decision d=observation.result();
        require(d!=null && "block".equals(d.decision()) && d.incidentId()!=null &&
            d.incidentId().matches("[a-f0-9-]{36}") && d.evaluations()!=null && d.evaluations().size()<=64,
            "Invalid block record");
        boolean decisive=false;
        var seen=new HashSet<String>();
        for(Evaluation e:d.evaluations()) {
            require(e!=null && seen.add(e.rule_id()) && (e.decisive()?"block":"allow").equals(e.result())
                && e.reason()!=null && e.reason().length()<=256,"Bad evaluation");
            decisive|=e.decisive();
            if(e.rule_id()==null) {
                require(e.decisive() && e.version()==0 && e.request_count_evidence()==null,"Invalid coverage result");
                continue;
            }
            var versions=db.query("select payload from ss_policy where id=? and rev=?",
                (rs,i)->read(rs.getString(1),Revision.class).rule(),e.rule_id(),e.version());
            require(versions.size()==1,"Unknown rule version");
            var r=versions.getFirst();
            require(r.enabled() && (service.equals(r.service()) || "*".equals(r.service())) &&
                ("*".equals(r.action()) || c.action().equals(r.action()) ||
                 (r.action().startsWith("*.") && c.action().endsWith(r.action().substring(1)))), "Rule outside service scope");
            var count = e.request_count_evidence();
            if (count != null) {
                var definition = r.check().value();
                require("cel".equals(r.check().operator()) && definition.path("inputs").path("request_count").asText().equals("int")
                    && count.request_count() > 0 && count.window_seconds() == definition.path("windowSeconds").asInt(),
                    "Invalid request count evidence for this rule version");
            }
        }
        require(decisive,"No blocking evaluation");
        tx.executeWithoutResult(status -> {
            long now = System.currentTimeMillis();
            db.update("insert into ss_event(id,created,payload,application,source_service,block_decision) values (?,?,?,?,?,true)",
                d.incidentId(),now,encode(new Event(service,c,d,Instant.ofEpochMilli(now).toString())),owner(service),service);
            if (investigate) {
                db.update("insert into ss_investigation(incident,status,next_send,response_due) values(?,?,?,?)",
                    d.incidentId(),"pending",now,now+INVESTIGATION_WAIT_MS);
            }
        });
    }

    List<Dispatch> pendingInvestigations() {
        return db.query("select incident,generation from ss_investigation where status='pending' and next_send<=? order by next_send limit 10",
            (rs,i)->new Dispatch(rs.getString("incident"),rs.getInt("generation")),System.currentTimeMillis());
    }

    void deferInvestigation(Dispatch dispatch) {
        db.update("update ss_investigation set next_send=? where incident=? and generation=? and status='pending'",
            System.currentTimeMillis()+30_000,dispatch.incident(),dispatch.generation());
    }

    void submittedInvestigation(Dispatch dispatch) {
        db.update("update ss_investigation set status='submitted',response_due=? where incident=? and generation=? and status='pending'",
            System.currentTimeMillis()+INVESTIGATION_WAIT_MS,dispatch.incident(),dispatch.generation());
    }

    void expireInvestigations() {
        long now=System.currentTimeMillis();
        db.update("""
            update ss_investigation set failure_reason=case
                when status='pending' then 'RabbitMQ did not confirm delivery. Check the case broker and worker, then retry.'
                else 'The worker did not return a report in time. Check the worker logs, then retry.' end,
                status='failed',retry_at=null
            where status in ('pending','submitted','working','waiting_retry') and report is null
              and ((response_due>0 and response_due<=?) or
                (response_due=0 and incident in (select id from ss_event where created<=?)))
            """,now,now-INVESTIGATION_WAIT_MS);
    }

    boolean hasInvestigation(String id) {
        return db.queryForObject("select count(*) from ss_investigation where incident=?",Long.class,id)>0;
    }

    void saveReport(String id, com.fasterxml.jackson.databind.JsonNode report) {
        db.update("update ss_investigation set report=?, status='reviewed',failure_reason=null,retry_at=null where incident=? and report is null",
            encode(report),id);
    }

    void progressInvestigation(String id,int generation,Long retryAt,int providerStatus) {
        long now=System.currentTimeMillis();
        String reason=retryAt==null ? null : (providerStatus==429
            ? "Groq rate limited the request. An automatic retry is scheduled."
            : "The worker will retry after a temporary error.");
        db.update("""
            update ss_investigation set status=?,response_due=?,retry_at=?,failure_reason=?
            where incident=? and generation=? and report is null and status in ('submitted','working','waiting_retry')
            """,retryAt==null?"working":"waiting_retry",Math.max(now,retryAt==null?now:retryAt)+INVESTIGATION_WAIT_MS,
            retryAt,reason,id,generation);
    }

    void failInvestigation(String id,int generation,String kind,int providerStatus,long retryAt) {
        String reason=switch(providerStatus) {
            case 401,403 -> "Groq rejected the worker credentials. Check its Groq key and access, then retry.";
            case 429 -> "Groq rate limits exhausted automatic retries. Retry after your Groq quota recovers.";
            default -> "ProviderHTTPError".equals(kind)
                ? "Groq did not complete the investigation. Check the provider response in the worker logs, then retry."
                : "The worker failed to finish the investigation. Check its logs, then retry.";
        };
        db.update("update ss_investigation set status='failed',failure_reason=?,retry_at=? where incident=? and generation=? and report is null",
            reason,retryAt>0?retryAt:null,id,generation);
    }

    Investigation retryInvestigation(String id) {
        long now=System.currentTimeMillis();
        if(db.update("""
            update ss_investigation set status='pending',failure_reason=null,generation=generation+1,
                next_send=?,response_due=?,retry_at=null where incident=? and status='failed' and report is null
                and (retry_at is null or retry_at<=?)
            """,now,now+INVESTIGATION_WAIT_MS,id,now)!=1) {
            var current=investigation(id);
            if (current.report()!=null || !"failed".equals(current.status())) return current;
            if (current.retryAt()!=null && current.retryAt()>now)
                throw new ResponseStatusException(HttpStatus.TOO_MANY_REQUESTS,"Wait until Groq's displayed retry time");
            throw new ResponseStatusException(HttpStatus.CONFLICT,"Investigation could not be queued");
        }
        return investigation(id);
    }

    Investigation investigation(String id) {
        return db.query("select * from ss_investigation where incident=?",(rs,i)->{
            String report=rs.getString("report");
            return new Investigation(id,rs.getString("status"),report==null?null:read(report,com.fasterxml.jackson.databind.JsonNode.class),
                rs.getString("admin_decision"),rs.getString("admin_reason"),rs.getString("decided_at"),rs.getString("failure_reason"),rs.getObject("retry_at",Long.class));
        },id).stream().findFirst().orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND,"No investigation for this decision"));
    }

    Investigation decideInvestigation(String id, String decision, String reason) {
        require(Set.of("approved","rejected").contains(decision) && reason!=null && !reason.isBlank() && reason.length()<=1000,
            "Provide an approval or rejection and a reason");
        if(db.update("""
            update ss_investigation set admin_decision=?,admin_reason=?,decided_at=?
              where incident=? and status='reviewed' and admin_decision is null
            """,decision,reason.strip(),Instant.now().toString(),id)!=1)
            throw new ResponseStatusException(HttpStatus.CONFLICT,"Report is pending or already decided");
        return investigation(id);
    }

    Event event(String id) {
        return db.query("select payload from ss_event where id=?", (rs,i) -> readEvent(rs.getString(1)), id)
            .stream().findFirst().orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    List<Object> export(String id) {
        var messages = InvestigatorExport.messages(this, event(id));
        for (Object message : messages)
            require(encode(message).getBytes(java.nio.charset.StandardCharsets.UTF_8).length < 100000, "Message too large");
        return messages;
    }

    OverviewStatistics.Data overview(String period, String timeZone) {
        return OverviewStatistics.read(db, current(), this::readEvent, period, timeZone, Instant.now());
    }

    List<Event> events(int offset) {
        require(offset >= 0, "Invalid offset");
        return db.query("select payload from ss_event order by created desc,id limit 50 offset ?",
            (rs,i) -> readEvent(rs.getString(1)), offset);
    }

    record ServiceActivity(String service,String application,Long lastSeen,int connectedInstances,long recentBlocks) {}

    List<ServiceActivity> serviceActivity(long freshSince,long blocksSince) {
        return db.query("""
            select s.service,o.application,seen.seen,
                (select count(*) from ss_cap c where c.service=s.service and c.seen>=?) as live_instances,
                (select count(*) from ss_event e where e.source_service=s.service and e.block_decision=true
                    and e.application=o.application and e.created>=?) as recent_blocks
            from ss_service s join ss_service_owner o on o.service=s.service
                left join ss_service_seen seen on seen.service=s.service
            order by o.application,s.service
            """,(rs,i)->new ServiceActivity(rs.getString(1),rs.getString(2),rs.getObject(3,Long.class),
                rs.getInt(4),rs.getLong(5)),freshSince,blocksSince);
    }

    List<Event> serviceBlocks(String service,String application) {
        return db.query("""
            select payload from ss_event where source_service=? and application=? and block_decision=true
            order by created desc,id limit 10
            """,(rs,i)->readEvent(rs.getString(1)),service,application);
    }

    List<ServiceKey> services() { return services(null); }

    List<ServiceKey> services(String application) {
        return db.query("""
            select s.service,s.issued,(select count(*) from ss_cap c where c.service=s.service and c.seen>=?),o.application
            from ss_service s join ss_service_owner o on o.service=s.service
            """+(application==null?" order by s.service":" where o.application=? order by s.service"),
            (rs,i)->new ServiceKey(rs.getString(1),rs.getString(2),rs.getInt(3),rs.getString(4)),
            application==null?new Object[]{System.currentTimeMillis()-HEARTBEAT_FRESH_MS}:new Object[]{System.currentTimeMillis()-HEARTBEAT_FRESH_MS,application});
    }

    void provisionDocumentKey(String token) throws java.security.GeneralSecurityException {
        provisionService("document-service",token);
        tx.executeWithoutResult(status -> {
            String service="document-service";
            if (history("DOC-LIST").isEmpty()) {
                history("DOC-02").stream().findFirst().map(Revision::rule)
                    .filter(rule -> service.equals(rule.service()) && "documents.download".equals(rule.action()))
                    .ifPresent(rule -> add(new Rule("DOC-LIST",1,service,"documents.list","Document list permission",
                        rule.check(),rule.enabled(),false),"Preserve the configured document read permission for the list endpoint"));
            }
        });
    }

    void provisionService(String service,String token) {
        require(token.matches("[a-f0-9]{64}"),"Invalid provisioned service key");
        String digest=tokenDigest(token);
        tx.executeWithoutResult(status -> {
            boolean initialized=db.queryForObject("select count(*) from ss_service_provisioned where service=?",Long.class,service)>0;
            var keys=db.queryForList("select digest from ss_service where service=?",String.class,service);
            if (!initialized) {
                if (keys.isEmpty()) register(service,digest);
                else if (!keys.getFirst().equals(digest)) throw new IllegalStateException("Configured document key differs from the stored key");
                db.update("insert into ss_service_provisioned(service) values(?)",service);
            } else if (keys.isEmpty() || !keys.getFirst().equals(digest)) {
                org.slf4j.LoggerFactory.getLogger(PolicyStore.class).warn(
                    "Configured key revoked or rotated for {}. Update the service credential.",service);
            }
        });
    }

    void registerApplication(String application, String digest) {
        require(validApplication(application), "Invalid application ID");
        db.update("insert into ss_application(application,digest,issued) values (?,?,?)",
            application,digest,Instant.now().toString());
    }

    void provisionEnterpriseApplication(String token) {
        require(token.matches("[a-f0-9]{64}"),"Invalid Enterprise IT application key");
        db.update("update ss_application set digest=? where application=? and digest is null",
            tokenDigest(token),DEFAULT_APPLICATION);
    }

    List<Application> applications() {
        return db.query("""
            select a.application,a.issued,(select count(*) from ss_service_owner o join ss_service s on s.service=o.service
                where o.application=a.application)
            from ss_application a order by a.application
            """,(rs,i)->new Application(rs.getString(1),rs.getString(2),rs.getInt(3)));
    }

    void verifyApplication(String application, String digest) {
        if (db.queryForObject("select count(*) from ss_application where application=? and digest=?",
                Long.class,application,digest)==0) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
    }

    String eventApplication(String id) {
        return db.query("select application from ss_event where id=?",(rs,i)->rs.getString(1),id)
            .stream().findFirst().orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
    }

    private static boolean validApplication(String name) {
        return name!=null && name.matches("[a-z0-9][a-z0-9-]{0,62}");
    }

    private static String tokenDigest(String token) {
        try {
            return HexFormat.of().formatHex(java.security.MessageDigest.getInstance("SHA-256")
                .digest(token.getBytes(java.nio.charset.StandardCharsets.UTF_8)));
        } catch (java.security.GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    private String owner(String service) {
        return db.query("select application from ss_service_owner where service=?",(rs,i)->rs.getString(1),service)
            .stream().findFirst().orElse(DEFAULT_APPLICATION);
    }

    void register(String name, String digest) {
        register(DEFAULT_APPLICATION,name,digest);
    }

    void register(String application,String name,String digest) {
        require(name(name), "Invalid service name");
        tx.executeWithoutResult(status->{
            var owner=db.queryForList("select application from ss_service_owner where service=?",String.class,name);
            if (!owner.isEmpty() && !owner.getFirst().equals(application))
                throw new ResponseStatusException(HttpStatus.CONFLICT,"Service name belongs to another application");
            if (owner.isEmpty()) {
                if (!DEFAULT_APPLICATION.equals(application) && current().stream().anyMatch(rule->name.equals(rule.service())))
                    throw new ResponseStatusException(HttpStatus.CONFLICT,"Service name is reserved");
                db.update("insert into ss_service_owner(service,application) values(?,?)",name,application);
            }
            db.update("insert into ss_service(service,digest,issued) values (?,?,?)", name, digest, Instant.now().toString());
        });
    }

    void installCoverage(String resource) throws Exception {
        try (var input=getClass().getResourceAsStream(resource)) {
            var rules=json.readValue(input,Rule[].class);
            tx.executeWithoutResult(status->{
                for (Rule rule:rules) if (history(rule.id()).isEmpty()) add(rule,"Enterprise IT route coverage");
            });
        }
    }

    void revoke(String service) {
        tx.executeWithoutResult(status->{
            db.update("delete from ss_service where service=?", service);
            db.update("delete from ss_cap where service=?",service);
        });
    }

    String service(String digest) {
        return db.query("select service from ss_service where digest=?", (rs,i) -> rs.getString(1), digest)
            .stream().findFirst().orElseThrow(() -> new ResponseStatusException(HttpStatus.UNAUTHORIZED));
    }
}
