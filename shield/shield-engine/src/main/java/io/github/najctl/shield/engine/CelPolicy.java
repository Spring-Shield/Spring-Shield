package io.github.najctl.shield.engine;

import com.fasterxml.jackson.databind.JsonNode;
import dev.cel.common.types.SimpleType;
import dev.cel.compiler.CelCompilerFactory;
import dev.cel.runtime.CelRuntime;
import dev.cel.runtime.CelRuntimeFactory;
import io.github.najctl.shield.api.Shield.*;
import java.util.*;
import static io.github.najctl.shield.engine.PolicyEngine.require;

/** A rule is deny-only. It cannot grant a right absent from the baseline policy. */
public record CelPolicy(Map<String,String> inputs, int windowSeconds,
                        CelRuntime.Program countWhen, CelRuntime.Program deny) {
    private static final CelRuntime RUNTIME = CelRuntimeFactory.standardCelRuntimeBuilder().build();
    public static final String COUNT = "request_count";
    public static boolean validCapability(String name, String type) {
        return name != null && name.matches("[a-z][a-z0-9_]{0,47}") && type != null
            && Set.of("bool","int","string").contains(type) && (!COUNT.equals(name) || "int".equals(type));
    }

    public static CelPolicy parse(JsonNode spec) {
        require(spec != null && spec.isObject() && spec.size()==4 && spec.path("inputs").isObject()
            && spec.path("windowSeconds").isInt() && spec.path("expression").isTextual()
            && spec.path("countWhen").isTextual(), "Expected inputs, expression, windowSeconds and countWhen");
        var inputs = new TreeMap<String,String>();
        spec.get("inputs").fields().forEachRemaining(e -> {
            require(validCapability(e.getKey(),e.getValue().textValue()), "Invalid capability name or type");
            inputs.put(e.getKey(),e.getValue().textValue());
        });
        require(!inputs.isEmpty() && inputs.size()<=16, "Declare 1 to 16 plugin inputs");
        int seconds=spec.get("windowSeconds").intValue();
        String gate=spec.get("countWhen").textValue();
        String expr=spec.get("expression").textValue();
        boolean counting=inputs.containsKey(COUNT);
        require(counting ? seconds>0 && seconds<=86400 && !gate.isBlank() && expr.matches("(?s).*\\brequest_count\\b.*")
                         : seconds==0 && gate.isEmpty(), "Counters need a 1–86400 second window and countWhen");
        var regular = new TreeMap<>(inputs);
        regular.remove(COUNT);
        var used=new HashSet<String>();
        var deny=compile(expr,inputs,used);
        require(!used.isEmpty() && (!counting || used.contains(COUNT)), "Deny condition must use declared capabilities");
        var countWhen=counting?compile(gate,regular,used):null;
        require(used.equals(inputs.keySet()),"Remove unused plugin inputs");
        return new CelPolicy(Map.copyOf(inputs),seconds,countWhen,deny);
    }

    private static CelRuntime.Program compile(String expression, Map<String,String> types, Set<String> used) {
        require(!expression.isBlank() && expression.length()<=512, "CEL must be 1 to 512 characters");
        var builder=CelCompilerFactory.standardCelCompilerBuilder().setStandardMacros().setResultType(SimpleType.BOOL);
        types.forEach((name,type)->builder.addVar(name,switch(type) {
            case "bool" -> SimpleType.BOOL;
            case "int" -> SimpleType.INT;
            default -> SimpleType.STRING;
        }));
        try {
            var ast=builder.build().compile(expression).getAst();
            require(ast.getResultType().equals(SimpleType.BOOL),"Expected a boolean expression");
            ast.getReferenceMap().values().forEach(ref->{
                if(types.containsKey(ref.name())) used.add(ref.name());
            });
            return RUNTIME.createProgram(ast);
        } catch (Exception e) {
            throw new org.springframework.web.server.ResponseStatusException(
                org.springframework.http.HttpStatus.BAD_REQUEST,"Invalid CEL. Check input names, types and boolean result.");
        }
    }

    public List<String> missing(Map<String,String> available) {
        return inputs.keySet().stream().filter(k->!inputs.get(k).equals(available.get(k))).sorted().toList();
    }

    public boolean blocks(Context context, Rule rule, Map<String,Plugin> plugins) throws Exception {
        return evaluate(context, rule, plugins).blocked();
    }

    record Result(boolean blocked, Long requestCount) {}

    Result evaluate(Context context, Rule rule, Map<String,Plugin> plugins) throws Exception {
        Map<String,Object> facts=new HashMap<>();
        for (var entry:inputs.entrySet()) {
            if (COUNT.equals(entry.getKey())) continue;
            Object value=plugins.get(entry.getKey()).read(context,rule,windowSeconds);
            boolean valid=switch(entry.getValue()) {
                case "bool" -> value instanceof Boolean;
                case "string" -> value instanceof String s && s.length()<=1024;
                default -> value instanceof Long;
            };
            if (!valid) throw new IllegalStateException("Invalid plugin output");
            facts.put(entry.getKey(),value);
        }
        Long observedCount = null;
        if (countWhen!=null) {
            boolean applicable=(Boolean)countWhen.eval(facts);
            Object count=applicable?plugins.get(COUNT).read(context,rule,windowSeconds):0L;
            if (!(count instanceof Long n) || n<0 || (applicable && n==0)) throw new IllegalStateException("Bad count");
            facts.put(COUNT, count);
            if (applicable) observedCount = n;
        }
        return new Result((Boolean)deny.eval(facts), observedCount);
    }
}
