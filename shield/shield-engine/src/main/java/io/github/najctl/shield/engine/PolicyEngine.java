package io.github.najctl.shield.engine;

import com.fasterxml.jackson.databind.JsonNode;
import io.github.najctl.shield.api.Shield.*;
import java.util.*;
import java.util.stream.StreamSupport;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

public final class PolicyEngine {
    public static void require(boolean ok, String detail) {
        if (!ok) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, detail);
    }

    public static boolean name(String s) {
        return s != null && s.matches("[A-Za-z0-9][A-Za-z0-9._:-]{0,119}");
    }

    private static boolean scalar(JsonNode v) {
        return v != null && (v.isBoolean() || v.isNumber() || (v.isTextual() && v.asText().length() <= 256));
    }

    private static boolean list(JsonNode v) {
        return v != null && v.isArray() && v.size() <= 100 &&
            StreamSupport.stream(v.spliterator(), false).allMatch(PolicyEngine::scalar);
    }

    public static void validate(Rule r) {
        require(name(r.id()) && (name(r.service()) || "*".equals(r.service())), "Invalid rule ID or service");
        String a = r.action();
        require(name(a) || "*".equals(a) || (a != null && a.startsWith("*.") && name(a.substring(2))), "Invalid action");
        require(r.label() != null && !r.label().isBlank() && r.label().length() <= 150, "Provide a short label");
        Check c = r.check();
        require(c != null && name(c.field()) && c.operator() != null && c.value() != null, "Incomplete condition");
        JsonNode v = c.value();
        if (c.operator().equals("cel")) {
            require(name(r.service()) && name(a) && "deny".equals(c.field()) && !r.adjustable(), "CEL requires a concrete service, action and deny effect");
            CelPolicy.parse(v);
            return;
        }
        require(switch (c.operator()) {
            case "eq" -> scalar(v);
            case "max" -> v.isNumber() && v.decimalValue().signum() >= 0;
            case "any", "in" -> list(v) && !v.isEmpty();
            default -> false;
        }, "Invalid operator or value. Use a number for max and a nonempty array for any or in");
    }

    private static boolean contains(JsonNode options, JsonNode actual) {
        for (var option : options) if (option.equals(actual)) return true;
        return false;
    }

    public static boolean passes(Check c, JsonNode actual) {
        if (actual == null || actual.isNull()) return false;
        return switch (c.operator()) {
            case "eq" -> c.value().equals(actual);
            case "in" -> contains(c.value(), actual);
            case "any" -> list(actual) && StreamSupport.stream(actual.spliterator(), false)
                .anyMatch(v -> contains(c.value(), v));
            case "max" -> actual.isNumber() && actual.decimalValue().signum() >= 0
                && actual.decimalValue().compareTo(c.value().decimalValue()) <= 0;
            default -> false;
        };
    }

    public static void validateContext(String service, Context c) {
        require(c!=null,"Missing context");
        require(name(service) && name(c.company()) && name(c.actor()) && name(c.action()), "Invalid request identifiers");
        require(c.facts() != null && c.facts().size() <= 100 && c.facts().entrySet().stream()
            .allMatch(e -> name(e.getKey()) && (scalar(e.getValue()) || list(e.getValue()))), "Invalid facts");
    }

    public static Decision decide(String service, Context c, List<Rule> rules) {
        validateContext(service,c);
        List<Evaluation> results = new ArrayList<>();
        boolean covered = false;
        for (var r : rules) {
            if (!r.enabled() || !(r.service().equals("*") || r.service().equals(service))) continue;
            boolean exact = r.action().equals(c.action());
            if (!exact && !r.action().equals("*") &&
                !(r.action().startsWith("*.") && c.action().endsWith(r.action().substring(1)))) continue;
            if ("cel".equals(r.check().operator())) {
                results.add(new Evaluation(r.id(), r.version(), "block", true, "Requires local CEL enforcement"));
                continue;
            }
            covered |= exact && r.service().equals(service);
            var fact = c.facts().get(r.check().field());
            boolean ok = passes(r.check(), fact);
            results.add(new Evaluation(r.id(), r.version(), ok ? "allow" : "block", !ok,
                ok ? "matched" : fact == null ? "missing " + r.check().field() : "failed " + r.check().field()));
        }
        if (!covered) results.add(new Evaluation(null, 0, "block", true, "No active service rule for this action"));
        boolean block = results.stream().anyMatch(Evaluation::decisive);
        return new Decision(UUID.randomUUID().toString(), block ? "block" : "allow", results);
    }
}
