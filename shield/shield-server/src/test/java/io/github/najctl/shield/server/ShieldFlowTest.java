package io.github.najctl.shield.server;

import com.fasterxml.jackson.databind.*;
import io.github.najctl.shield.api.Shield.*;
import io.github.najctl.shield.client.*;
import java.net.URI;
import java.time.Duration;
import java.util.*;
import java.io.IOException;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;
import org.springframework.http.*;
import org.springframework.mock.web.*;
import static org.junit.jupiter.api.Assertions.*;

@SpringBootTest(webEnvironment=SpringBootTest.WebEnvironment.RANDOM_PORT,properties={
    "spring.datasource.url=jdbc:h2:mem:integration","spring-shield.host.admin-token=012345678901234567890123456789ab"})
class ShieldFlowTest {
    @Autowired TestRestTemplate rest;
    @Autowired ObjectMapper json;
    @LocalServerPort int port;
    static final String ADMIN="012345678901234567890123456789ab";

    ResponseEntity<JsonNode> call(String token,HttpMethod method,String path,Object payload) {
        var headers=new HttpHeaders();
        headers.setBearerAuth(token);
        return rest.exchange("/shield/v1/"+path,method,new HttpEntity<>(payload,headers),JsonNode.class);
    }

    @Test void realHttpWorkflow() throws Exception {
        assertEquals(401,call("wrong",HttpMethod.GET,"rules",null).getStatusCode().value());
        var rules=call(ADMIN,HttpMethod.GET,"rules",null).getBody();
        assertEquals(60,rules.size());
        assertEquals(2,call(ADMIN,HttpMethod.GET,"rules/CORE-09",null).getBody().size());
        var key=call(ADMIN,HttpMethod.POST,"services/it-support-service",null).getBody().get("token").asText();
        assertEquals(401,call(key,HttpMethod.GET,"rules",null).getStatusCode().value());
        var uri=URI.create("http://127.0.0.1:"+port);
        try(var client=new ShieldClient(uri,key,Duration.ofSeconds(5))) {
            Map<String,JsonNode> facts=new HashMap<>();
            for(var f:List.of("identity_verified","actor_active","company_matches_actor","record_in_company","technician_eligible_in_company"))
                facts.put(f,json.valueToTree(true));
            facts.put("roles",json.valueToTree(List.of("company-admin")));
            facts.put("ticket_status",json.valueToTree("OPEN"));
            var context=new Context("novalume","admin-1","support.assign-technician",facts);
            var filter=new ShieldClientAutoConfiguration().shieldFilter(client,req->context).getFilter();
            var res=new MockHttpServletResponse();
            var chain=new MockFilterChain();
            filter.doFilter(new MockHttpServletRequest(),res,chain);
            assertNotNull(chain.getRequest());
            assertNotNull(res.getHeader("X-Shield-Incident"));
            facts.put("ticket_status",json.valueToTree("RESOLVED"));
            res=new MockHttpServletResponse();
            chain=new MockFilterChain();
            filter.doFilter(new MockHttpServletRequest(),res,chain);
            assertNull(chain.getRequest());
            assertEquals(403,res.getStatus());
            var events=call(ADMIN,HttpMethod.GET,"events",null).getBody();
            assertEquals(2,events.size());
            assertEquals("block",events.at("/0/result/decision").asText());
            var exported=call(ADMIN,HttpMethod.GET,"events/"+events.at("/0/result/incidentId").asText()+"/messages",null).getBody();
            assertEquals(9,exported.size());
            assertEquals("case",exported.at("/7/type").asText());
            assertEquals("alert",exported.at("/8/type").asText());
            facts.remove("ticket_status");
            assertEquals("block",client.check(context).decision());
            var unknown=new Context("novalume","admin-1","support.new",facts);
            assertEquals("block",client.check(unknown).decision());
            var rule=new Rule("NEW-1",0,"it-support-service","support.new","Allow open",new Check("actor_active","eq",json.valueToTree(true)),true,false);
            var change=Map.of("rule",rule,"reason","New action");
            assertEquals(200,call(ADMIN,HttpMethod.POST,"rules",change).getStatusCode().value());
            assertEquals(409,call(ADMIN,HttpMethod.POST,"rules",change).getStatusCode().value());
            assertEquals("allow",client.check(unknown).decision());
            var off=new Rule(rule.id(),1,rule.service(),rule.action(),rule.label(),rule.check(),false,false);
            assertEquals(200,call(ADMIN,HttpMethod.POST,"rules",Map.of("rule",off,"reason","Pause")).getStatusCode().value());
            assertEquals("block",client.check(unknown).decision());
            assertEquals(2,call(ADMIN,HttpMethod.GET,"rules/NEW-1",null).getBody().size());
            call(ADMIN,HttpMethod.DELETE,"services/it-support-service",null);
            assertThrows(IOException.class,()->client.check(context));
            res=new MockHttpServletResponse();
            filter.doFilter(new MockHttpServletRequest(),res,new MockFilterChain());
            assertEquals(503,res.getStatus());
        }
    }
}
