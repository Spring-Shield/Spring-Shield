package io.github.najctl.shield.host;

import io.github.najctl.shield.api.Shield.*;
import java.util.*;
import static io.github.najctl.shield.engine.PolicyEngine.require;

/** Offline handoff to the orchestrator. Never involve an LLM in request enforcement. */
final class InvestigatorExport {
    static List<Object> messages(PolicyStore store, PolicyStore.Event event) {
        var c = event.context();
        var d = event.result();
        var scope = Map.of("application", store.eventApplication(d.incidentId()), "company", c.company());
        var messages = new ArrayList<Object>();
        var evaluations = d.evaluations().stream().filter(e -> e.rule_id()!=null).toList();
        require(evaluations.size()<=64, "The Investigator supports up to 64 evaluations");
        for (Evaluation e : evaluations) {
            Rule r = store.history(e.rule_id()).stream().map(PolicyStore.Revision::rule)
                .filter(x -> x.version()==e.version()).findFirst().orElseThrow();
            Check check = r.check();
            var definition = Map.of("service",r.service(),"action",r.action(),"check",r.adjustable()
                ? Map.of("field",check.field(),"operator",check.operator(),"parameter","limit") : check);
            var rule = Map.of("id",r.id(),"version",r.version(),"title",r.label(),"definition",definition,
                "parameters",r.adjustable()? Map.of("limit",check.value()) : Map.of(),
                "editable",r.adjustable()? List.of("limit") : List.of());
            messages.add(Map.of("schema_version",2,"type","rule","scope",scope,"rule",rule));
        }
        var evidence = new ArrayList<Map<String, Object>>();
        evidence.add(Map.of("id", "observed-facts", "data", c.facts()));
        var counts = evaluations.stream().filter(e -> e.request_count_evidence() != null).map(e -> {
            RequestCount count = e.request_count_evidence();
            return Map.of("rule_id", e.rule_id(), "version", e.version(), "request_count", count.request_count(),
                "window_seconds", count.window_seconds(), "decisive", e.decisive());
        }).toList();
        if (!counts.isEmpty())
            evidence.add(Map.of("id", "request-count", "data", Map.of("measurements", counts)));
        var record = Map.of("id",d.incidentId(),"revision",1,"service",event.service(),"action",c.action(),
            "decision",d.decision(),"summary",evaluations.size()==d.evaluations().size()
                ? "Shield evaluated " + c.action() : "No active service rule covers " + c.action(),
            "evaluations",evaluations,"evidence",evidence);
        messages.add(Map.of("schema_version",2,"type","case","scope",scope,"case",record));
        messages.add(Map.of("schema_version",2,"type","alert","scope",scope,"incident_id",d.incidentId(),"revision",1));
        return messages;
    }
}
