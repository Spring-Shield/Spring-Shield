package io.github.najctl.shield.api;

import com.fasterxml.jackson.databind.JsonNode;
import java.util.List;
import java.util.Map;

public final class Shield {
    private Shield() {}

    /** Only server-derived facts. Do not put credentials or request bodies here. */
    public record Context(String company, String actor, String action, Map<String, JsonNode> facts) {}
    public record Check(String field, String operator, JsonNode value) {}
    public record Rule(String id, int version, String service, String action, String label,
                       Check check, boolean enabled, boolean adjustable) {}
    public record RequestCount(long request_count, int window_seconds) {}
    public record Evaluation(String rule_id, int version, String result, boolean decisive, String reason,
                             RequestCount request_count_evidence) {
        public Evaluation(String rule_id, int version, String result, boolean decisive, String reason) {
            this(rule_id, version, result, decisive, reason, null);
        }
    }
    public record Decision(String incidentId, String decision, List<Evaluation> evaluations) {}
}
