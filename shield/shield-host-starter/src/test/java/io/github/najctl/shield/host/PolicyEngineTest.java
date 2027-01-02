package io.github.najctl.shield.host;

import io.github.najctl.shield.engine.PolicyEngine;

import com.fasterxml.jackson.databind.*;
import io.github.najctl.shield.api.Shield.*;
import org.junit.jupiter.api.Test;
import java.nio.file.Path;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class PolicyEngineTest {
    @Test void matchesInvestigatorCatalogueAndEveryExample() throws Exception {
        var mapper = new ObjectMapper();
        var source = mapper.readTree(Path.of("../../agents/investigator/fixtures/rules.json").toFile());
        Rule[] rules = mapper.readValue(getClass().getResourceAsStream("/shield-policies.json"), Rule[].class);
        assertEquals(62, rules.length);
        Set<String> seen = new HashSet<>();
        for (var group : List.of("rules", "historical_revisions")) {
            for (var original : source.get(group)) {
                var r = Arrays.stream(rules).filter(candidate -> candidate.id().equals(original.get("id").asText())
                    && candidate.version()==original.get("version").asInt()).findFirst().orElseThrow();
                assertTrue(seen.add(r.id()+"@"+r.version()));
                PolicyEngine.validate(r);
                assertEquals(original.get("check"),mapper.valueToTree(r.check()));
                assertEquals(original.get("service").asText(),r.service());
                assertEquals(original.get("action").asText(),r.action());
                assertTrue(r.enabled());
                assertTrue(PolicyEngine.passes(r.check(), original.at("/samples/allow")),r.id());
                assertFalse(PolicyEngine.passes(r.check(), original.at("/samples/block")),r.id());
                assertFalse(PolicyEngine.passes(r.check(), null));
            }
        }
        assertEquals(61,seen.size());
        assertTrue(Arrays.stream(rules).anyMatch(rule -> "DOC-LIST".equals(rule.id())
            && "documents.list".equals(rule.action())));
    }
}
