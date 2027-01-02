package io.github.najctl.shield.engine;

import java.util.*;
import io.github.najctl.shield.api.Shield.*;
import io.github.najctl.shield.engine.Distribution.Snapshot;
import static io.github.najctl.shield.engine.PolicyEngine.*;

/** Build once per snapshot. Exact action lookup plus suffix matches at dot boundaries. */
public final class LocalEngine {
    private final Map<String,List<Rule>> base=new HashMap<>();
    private final Map<String,List<Guard>> guards=new HashMap<>();
    private final Map<String,Plugin> plugins;
    private final String service;
    private record Guard(Rule rule,CelPolicy policy) {}

    public LocalEngine(Snapshot snapshot, Map<String,Plugin> plugins) {
        this.plugins=Map.copyOf(plugins);
        service=snapshot.service();
        require(name(service),"Invalid service");
        var ids=new HashSet<String>();
        for (Rule r:snapshot.rules()) {
            require(r.version()>0 && ids.add(r.id()) && (service.equals(r.service()) || "*".equals(r.service())), "Invalid snapshot");
            validate(r);
            if (!r.enabled()) continue;
            if ("cel".equals(r.check().operator())) {
                var spec=CelPolicy.parse(r.check().value());
                guards.computeIfAbsent(r.action(),k->new ArrayList<>()).add(new Guard(r,spec));
            } else base.computeIfAbsent(r.action(),k->new ArrayList<>()).add(r);
        }
    }

    public Decision check(Context context) {
        String action=context.action();
        require(name(action),"Invalid action");
        var matched=new ArrayList<>(base.getOrDefault("*",List.of()));
        matched.addAll(base.getOrDefault(action,List.of()));
        for(int dot=action.indexOf('.');dot>=0;dot=action.indexOf('.',dot+1))
            matched.addAll(base.getOrDefault("*"+action.substring(dot),List.of()));
        Decision baseline=decide(service,context,matched);
        if ("block".equals(baseline.decision())) return baseline;
        var evaluations=new ArrayList<>(baseline.evaluations());
        for (var guard:guards.getOrDefault(action,List.of())) {
            Rule r=guard.rule();
            boolean block;
            String reason;
            RequestCount evidence = null;
            try {
                for (var input:guard.policy().inputs().entrySet()) {
                    Plugin plugin=plugins.get(input.getKey());
                    if (plugin==null || !input.getValue().equals(plugin.type())) throw new IllegalStateException();
                }
                var result=guard.policy().evaluate(context,r,plugins);
                block=result.blocked();
                reason=block?"CEL deny condition matched":"CEL deny condition false";
                if (result.requestCount()!=null) {
                    evidence = new RequestCount(result.requestCount(), guard.policy().windowSeconds());
                    reason+="; request_count="+evidence.request_count()+" in a "+evidence.window_seconds()+"s window";
                }
            } catch (Exception unavailable) {
                block=true;
                reason="Required plugin or evaluation unavailable";
            }
            evaluations.add(new Evaluation(r.id(),r.version(),block?"block":"allow",block,reason,evidence));
        }
        return new Decision(baseline.incidentId(),evaluations.stream().anyMatch(Evaluation::decisive)?"block":"allow",evaluations);
    }
}
