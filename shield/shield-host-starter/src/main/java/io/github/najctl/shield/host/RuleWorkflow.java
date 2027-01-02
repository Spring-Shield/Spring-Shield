package io.github.najctl.shield.host;

import io.github.najctl.shield.api.Shield.*;
import io.github.najctl.shield.engine.*;
import io.github.najctl.shield.engine.Distribution.*;
import java.util.*;
import java.time.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;
import static io.github.najctl.shield.engine.PolicyEngine.*;

final class RuleWorkflow {
    record Request(String service,String action,String intent) {}
    record RevisionRequest(int version,String intent) {}
    record Proposal(String id,Rule rule,String reason,String createdAt) {}
    record Result(Proposal draft,List<String> missing) {}
    private final PolicyStore store;
    private final GroqBuilder builder;
    private final ObjectMapper mapper;
    private final Runnable notifyClients;

    RuleWorkflow(PolicyStore store,GroqBuilder builder,ObjectMapper mapper,Runnable notifyClients) {
        this.store=store;
        this.builder=builder;
        this.mapper=mapper;
        this.notifyClients=notifyClients;
    }

    Snapshot sync(String service,Registration registration) {
        var caps=registration.capabilities();
        require(name(registration.instance()) && caps!=null && caps.size()<=64 &&
            caps.entrySet().stream().allMatch(e->CelPolicy.validCapability(e.getKey(),e.getValue())), "Invalid plugin registration");
        store.heartbeat(service,registration);
        return new Snapshot(service,store.current().stream()
            .filter(r->service.equals(r.service()) || "*".equals(r.service())).toList());
    }

    Map<String,String> available(String service) {
        var instances=store.instances(service);
        if(instances.isEmpty()) return Map.of();
        var result=new TreeMap<>(instances.getFirst().capabilities());
        for(var instance:instances) result.entrySet().retainAll(instance.capabilities().entrySet());
        return result;
    }

    private void target(String service,String action) {
        require(name(service) && name(action) && store.current().stream().anyMatch(r->
            r.enabled() && service.equals(r.service()) && action.equals(r.action()) && !"cel".equals(r.check().operator())),
            "Choose an existing service action with an enabled baseline rule.");
    }

    Result generate(Request request) {
        return generate(request,"CEL-"+UUID.randomUUID(),0,null);
    }

    Result revise(String ruleId,RevisionRequest request) {
        var prior=store.history(ruleId).stream().findFirst().orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND));
        Rule existing=prior.rule();
        require("cel".equals(existing.check().operator()),"Choose a published CEL rule");
        if(existing.version()!=request.version()) throw new ResponseStatusException(HttpStatus.CONFLICT,"Stale rule version");
        return generate(new Request(existing.service(),existing.action(),request.intent()),ruleId,existing.version(),prior);
    }

    private Result generate(Request request,String ruleId,int version,PolicyStore.Revision prior) {
        target(request.service(),request.action());
        require(request.intent()!=null && !request.intent().isBlank() && request.intent().length()<=1000,"Enter a short request.");
        var caps=available(request.service());
        if(caps.isEmpty()) return new Result(null,List.of("No live service with registered plugins"));
        var related=store.current().stream().filter(rule->rule.enabled()
            && (rule.service().equals(request.service()) || "*".equals(rule.service()))
            && (rule.action().equals(request.action()) || "*".equals(rule.action())
                || (rule.action().startsWith("*.") && request.action().endsWith(rule.action().substring(1)))))
            .filter(rule->!rule.id().equals(ruleId)).limit(12).toList();
        var answer=builder.draft(request,caps,ruleId,version,prior,related);
        var missing=new TreeSet<String>();
        answer.get("missing").forEach(x->missing.add(x.textValue()));
        var inputs=new TreeMap<String,String>();
        for(var item:answer.get("inputs")) {
            String k=item.textValue();
            if(!caps.containsKey(k)) missing.add(k);
            else inputs.put(k,caps.get(k));
        }
        if(!missing.isEmpty()) return new Result(null,List.copyOf(missing));
        var value=mapper.createObjectNode();
        value.set("inputs",mapper.valueToTree(inputs));
        for(var k:List.of("expression","windowSeconds","countWhen")) value.set(k,answer.get(k));
        String label=request.intent().strip();
        return stage(new Rule(ruleId,version,request.service(),request.action(),
            prior==null?label.substring(0,Math.min(140,label.length())):prior.rule().label(),
            new Check("deny","cel",value),prior==null||prior.rule().enabled(),false),label);
    }

    private List<String> check(Rule rule) {
        require(rule!=null && rule.check()!=null && "cel".equals(rule.check().operator()),"Expected a CEL rule");
        validate(rule);
        var history=store.history(rule.id());
        if(history.isEmpty()) require(rule.version()==0,"New rules must start at revision zero");
        else {
            Rule old=history.getFirst().rule();
            require("cel".equals(old.check().operator()) && old.service().equals(rule.service())
                 && old.action().equals(rule.action()),"Cannot replace a baseline or move a guard");
            if(old.version()!=rule.version()) throw new ResponseStatusException(HttpStatus.CONFLICT,"Stale draft");
        }
        if(!rule.enabled()) return List.of();
        target(rule.service(),rule.action());
        return CelPolicy.parse(rule.check().value()).missing(available(rule.service()));
    }

    Result stage(Rule rule,String reason) {
        require(reason!=null && !reason.isBlank() && reason.length()<=1000,"Provide a reason");
        var missing=check(rule);
        if(!missing.isEmpty()) return new Result(null,missing);
        var draft=new Proposal(UUID.randomUUID().toString(), rule,reason,Instant.now().toString());
        store.stage(draft);
        return new Result(draft,List.of());
    }

    Rule approve(String id) {
        var draft=store.draft(id);
        var missing=check(draft.rule());
        if(!missing.isEmpty()) throw new ResponseStatusException(HttpStatus.CONFLICT,"Unavailable plugins: "+String.join(", ",missing));
        var saved=store.approve(draft);
        notifyClients.run();
        return saved;
    }

    Rule baseline(Rule r,String reason) {
        require(r!=null && r.check()!=null && !"cel".equals(r.check().operator()) &&
            store.history(r.id()).stream().noneMatch(v->"cel".equals(v.rule().check().operator())),
            "CEL changes need an approved draft");
        Rule result=store.publish(r,reason);
        notifyClients.run();
        return result;
    }
}
