package io.github.najctl.shield.integration;

import io.github.najctl.shield.server.ShieldApplication;

import com.fasterxml.jackson.databind.*;
import io.github.najctl.shield.api.Shield.Context;
import io.github.najctl.shield.client.ContextResolver;
import org.junit.jupiter.api.Test;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.web.bind.annotation.*;
import java.net.URI;
import java.net.http.*;
import java.util.*;
import static org.junit.jupiter.api.Assertions.*;

class ClientServiceTest {
    @EnableAutoConfiguration(exclude=org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration.class)
    @RestController
    static class ProtectedService {
        @GetMapping({"/ticket/1","/ticket/2","/other"})
        String endpoint() { return "business handler reached"; }

        @Bean ContextResolver resolver(ObjectMapper mapper) {
            return request -> {
                var facts = new HashMap<String,JsonNode>();
                for (String name: List.of("identity_verified","actor_active","company_matches_actor",
                        "record_in_company","technician_eligible_in_company"))
                    facts.put(name,mapper.valueToTree(true));
                facts.put("roles",mapper.valueToTree(List.of("company-admin")));
                facts.put("ticket_status",mapper.valueToTree(request.getRequestURI().equals("/ticket/1")?"OPEN":"RESOLVED"));
                return new Context("north","actor-1",request.getRequestURI().equals("/other")
                    ? "unmapped" : "support.assign-technician",facts);
            };
        }
    }

    @Test void twoSpringApplicationsUseRealFilterAndHost() throws Exception {
        String admin=UUID.randomUUID().toString();
        try(var http=HttpClient.newHttpClient();
            var host=(ServletWebServerApplicationContext)new SpringApplicationBuilder(ShieldApplication.class)
                .run("--server.port=0","--spring.datasource.url=jdbc:h2:mem:twoapps","--spring-shield.host.admin-token="+admin)) {
            String origin="http://127.0.0.1:"+host.getWebServer().getPort();
            var issue=HttpRequest.newBuilder(URI.create(origin+"/shield/v1/services/it-support-service"))
                .header("Authorization","Bearer "+admin).POST(HttpRequest.BodyPublishers.noBody()).build();
            var reply=http.send(issue,HttpResponse.BodyHandlers.ofString());
            assertEquals(200,reply.statusCode());
            String key=new ObjectMapper().readTree(reply.body()).get("token").asText();
            try(var service=(ServletWebServerApplicationContext)new SpringApplicationBuilder(ProtectedService.class)
                .run("--server.port=0","--spring-shield.host.enabled=false","--spring-shield.client.enabled=true","--spring-shield.client.local=false",
                    "--spring-shield.client.token="+key,"--spring-shield.client.host="+origin)) {
                String base="http://127.0.0.1:"+service.getWebServer().getPort();
                for(var path:List.of("/ticket/1","/ticket/2","/other")) {
                    var res=http.send(HttpRequest.newBuilder(URI.create(base+path)).build(),HttpResponse.BodyHandlers.ofString());
                    assertEquals(path.equals("/ticket/1")?200:403,res.statusCode(),path);
                    assertTrue(res.headers().firstValue("X-Shield-Incident").isPresent());
                    assertEquals(path.equals("/ticket/1"),res.body().contains("business handler reached"));
                }
                host.close();
                var down=http.send(HttpRequest.newBuilder(URI.create(base+"/ticket/1")).build(),HttpResponse.BodyHandlers.ofString());
                assertEquals(503,down.statusCode());
                assertFalse(down.body().contains("business handler reached"));
            }
        }
    }
}
