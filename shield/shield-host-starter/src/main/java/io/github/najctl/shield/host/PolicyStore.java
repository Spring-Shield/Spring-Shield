package io.github.najctl.shield.host;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.najctl.shield.api.Shield.*;
import java.time.Instant;
import java.util.*;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.http.HttpStatus;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;
import static io.github.najctl.shield.host.PolicyEngine.*;

final class PolicyStore {
    record Revision(Rule rule, String reason, String changedAt) {}
    record Event(String service, Context context, Decision result, String recordedAt) {}
    record ServiceKey(String service, String issuedAt) {}
    private final JdbcTemplate db;
    private final ObjectMapper json;

    PolicyStore(JdbcTemplate db, ObjectMapper json, TransactionTemplate tx) throws Exception {
        this.db = db;
        this.json = json;
        db.execute("create table if not exists ss_policy (id varchar(120), rev integer, payload text not null, primary key(id,rev))");
        db.execute("create table if not exists ss_service (service varchar(120) primary key, digest varchar(64) not null unique, issued varchar(40) not null)");
        db.execute("create table if not exists ss_event (id varchar(36) primary key, created bigint not null, payload text not null)");
        db.execute("create index if not exists ss_created on ss_event(created)");
        if (db.queryForObject("select count(*) from ss_policy", Long.class) == 0) {
            try (var in = getClass().getResourceAsStream("/shield-policies.json")) {
                var seed = json.readValue(in, Rule[].class);
                tx.executeWithoutResult(status -> {
                    for (Rule r : seed) add(r, "Initial Enterprise IT policy");
                });
            }
        }
    }

    private String encode(Object value) {
        try { return json.writeValueAsString(value); }
        catch (Exception e) { throw new IllegalStateException("Cannot serialize Shield record", e); }
    }

    private <T> T read(String data, Class<T> type) {
        try { return json.readValue(data, type); }
        catch (Exception e) { throw new IllegalStateException("Cannot read Shield record", e); }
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
        require(reason != null && !reason.isBlank() && reason.length() <= 300, "Provide a short change reason");
        Integer previous = db.queryForObject("select coalesce(max(rev),0) from ss_policy where id=?", Integer.class, r.id());
        if (previous != r.version()) throw new ResponseStatusException(HttpStatus.CONFLICT, "Version changed");
        Rule next = new Rule(r.id(), previous+1, r.service(), r.action(), r.label(), r.check(), r.enabled(), r.adjustable());
        add(next, reason);
        return next;
    }

    Decision evaluate(String service, Context c, boolean persist) {
        Decision d = decide(service, c, current());
        if (persist) db.update("insert into ss_event(id,created,payload) values (?,?,?)",
            d.incidentId(), System.currentTimeMillis(), encode(new Event(service, c, d, Instant.now().toString())));
        return d;
    }

    List<Object> export(String id) {
        Event event = db.query("select payload from ss_event where id=?", (rs,i) -> read(rs.getString(1),Event.class), id)
            .stream().findFirst().orElseThrow(() -> new ResponseStatusException(HttpStatus.NOT_FOUND));
        var messages = InvestigatorExport.messages(this, event);
        for (Object message : messages)
            require(encode(message).getBytes(java.nio.charset.StandardCharsets.UTF_8).length < 100000, "Message too large");
        return messages;
    }

    List<Event> events(int offset) {
        require(offset >= 0, "Invalid offset");
        return db.query("select payload from ss_event order by created desc,id limit 50 offset ?",
            (rs,i) -> read(rs.getString(1), Event.class), offset);
    }

    List<ServiceKey> services() {
        return db.query("select service,issued from ss_service order by service", (rs,i) -> new ServiceKey(rs.getString(1),rs.getString(2)));
    }

    void register(String name, String digest) {
        require(name(name), "Invalid service name");
        db.update("insert into ss_service(service,digest,issued) values (?,?,?)", name, digest, Instant.now().toString());
    }

    void revoke(String service) {
        db.update("delete from ss_service where service=?", service);
    }

    String service(String digest) {
        return db.query("select service from ss_service where digest=?", (rs,i) -> rs.getString(1), digest)
            .stream().findFirst().orElseThrow(() -> new ResponseStatusException(HttpStatus.UNAUTHORIZED));
    }
}
