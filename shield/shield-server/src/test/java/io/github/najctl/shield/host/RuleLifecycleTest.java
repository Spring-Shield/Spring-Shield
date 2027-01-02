package io.github.najctl.shield.host;

import com.fasterxml.jackson.databind.*;
import com.sun.net.httpserver.HttpServer;
import io.github.najctl.shield.api.Shield.*;
import io.github.najctl.shield.client.*;
import io.github.najctl.shield.engine.Plugin;
import io.github.najctl.shield.server.ShieldApplication;
import java.net.*;
import java.net.http.*;
import java.util.*;
import java.util.concurrent.atomic.*;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.builder.SpringApplicationBuilder;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;
import org.springframework.context.annotation.*;
import org.springframework.web.bind.annotation.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.awaitility.Awaitility.await;
import static java.time.Duration.ofSeconds;

class RuleLifecycleTest {
    static final ObjectMapper JSON=new ObjectMapper();
    static final String ADMIN=UUID.randomUUID().toString();
    static final String ACTION="documents.download";
    static final String SERVICE="document-service";
    static final String EXPRESSION="confidential && outside_hours && request_count > 50";
    static final Map<String,Object> INTENT=Map.of("service",SERVICE,"action",ACTION,"intent",
        "Outside hours block confidential downloads after 50 in 10 minutes per user");
    final HttpClient http=HttpClient.newHttpClient();
    final AtomicInteger mode=new AtomicInteger();
    HttpServer mock;
    ServletWebServerApplicationContext host;
    String url,key;
    static URI mockEndpoint;

    @Configuration(proxyBeanMethods=false)
    static class Provider {
        @Bean @Primary GroqBuilder testBuilder(ObjectMapper mapper) {
            return new GroqBuilder(mapper,"test-only","openai/gpt-oss-20b",mockEndpoint);
        }
    }

    @RestController
    @EnableAutoConfiguration(exclude=org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration.class)
    static class DocumentService {
        @Bean ContextResolver resolver(){
            return req->new Context("company","test-user",
                req==null || req.getRequestURI().equals("/download") ? ACTION : "unknown", Map.of(
                "identity_verified",JSON.valueToTree(true),"company_matches_actor",JSON.valueToTree(true),
                "actor_active",JSON.valueToTree(true),"record_in_company",JSON.valueToTree(true),
                "roles",JSON.valueToTree(List.of("auditor")),"confidential",JSON.valueToTree(true)));
        }
        @Bean Plugin afterHours(){
            return new Plugin(){
                public String name(){return "outside_hours";}
                public String type(){return "bool";}
                public Object read(Context context,Rule rule,int seconds){return true;}
            };
        }
        @GetMapping("/download") String document(){return "file";}
    }

    @BeforeEach void start() throws Exception {
        mock=HttpServer.create(new InetSocketAddress("127.0.0.1",0),0);
        mockEndpoint=URI.create("http://127.0.0.1:"+mock.getAddress().getPort()+"/groq");
        mock.createContext("/groq",exchange->{
            var req=JSON.readTree(exchange.getRequestBody());
            int status=mode.get()==2?429:200;
            if(!"Bearer test-only".equals(exchange.getRequestHeaders().getFirst("Authorization"))
                || !req.at("/response_format/json_schema/strict").asBoolean()
                || !req.at("/messages/1/content").asText().contains(ACTION)) status=400;
            var reply=Map.of("expression",mode.get()==1?"unknown >":EXPRESSION,"windowSeconds",600,
                "countWhen","confidential","inputs",List.of("confidential","outside_hours","request_count"),
                "missing",mode.get()==4?List.of("classification"):List.of());
            var body=JSON.writeValueAsBytes(Map.of("choices",List.of(Map.of("finish_reason","stop",
                "message",Map.of("content",mode.get()==3?"invalid":JSON.writeValueAsString(reply))))));
            if(status==429) exchange.getResponseHeaders().set("Retry-After","23");
            exchange.sendResponseHeaders(status,body.length);
            try(var out=exchange.getResponseBody()){out.write(body);}
        });
        mock.start();
        String port=System.getenv("SHIELD_TEST_RABBIT_PORT");
        host=(ServletWebServerApplicationContext)new SpringApplicationBuilder(ShieldApplication.class,Provider.class)
            .run("--server.port=0","--spring.datasource.url=jdbc:h2:mem:"+UUID.randomUUID(),
                 "--spring-shield.host.admin-token="+ADMIN,"--spring-shield.rabbit.enabled="+(port!=null),
                 "--spring.rabbitmq.host=127.0.0.1","--spring.rabbitmq.port="+(port==null?5672:port));
        url="http://127.0.0.1:"+host.getWebServer().getPort();
        key=post(ADMIN,"services/"+SERVICE,null,200).get("token").asText();
    }

    @AfterEach void close(){
        if(host!=null)host.close();
        mock.stop(0);
        http.close();
    }

    JsonNode post(String token,String path,Object data,int expected) throws Exception {
        var req=HttpRequest.newBuilder(URI.create(url+"/shield/v1/"+path))
            .header("Authorization","Bearer "+token).header("Content-Type","application/json")
            .POST(data==null?HttpRequest.BodyPublishers.noBody():HttpRequest.BodyPublishers.ofByteArray(JSON.writeValueAsBytes(data))).build();
        var res=http.send(req,HttpResponse.BodyHandlers.ofString());
        assertEquals(expected,res.statusCode(),path+" "+(res.statusCode()>=400?res.body():""));
        return JSON.readTree(res.body());
    }

    JsonNode sync(String id,boolean counter) throws Exception {
        var caps=new HashMap<>(Map.of("confidential","bool","outside_hours","bool"));
        if(counter)caps.put("request_count","int");
        return post(key,"sync",Map.of("instance",id,"capabilities",caps),200);
    }

    @Test void approvalChecksScopeCapabilitiesAndVersions() throws Exception {
        post(ADMIN,"sync",Map.of("instance","fake","capabilities",Map.of()),401);
        post(key,"drafts/groq",INTENT,401);
        var before=sync("one",true);
        assertTrue(before.get("rules").size()<60);
        var result=post(ADMIN,"drafts/groq",INTENT,200);
        var draft=result.get("draft");
        assertNotNull(draft);
        var route="drafts/"+draft.get("id").asText()+"/approve";
        assertEquals(before,sync("one",true));
        post(key,route,null,401);
        post(ADMIN,"rules",Map.of("rule",draft.get("rule"),"reason","bypass"),400);
        sync("two",false);
        post(ADMIN,route,null,409);
        assertEquals("request_count",post(ADMIN,"drafts/groq",INTENT,200).at("/missing/0").asText());
        sync("two",true);
        var v1=post(ADMIN,route,null,200);
        assertEquals(1,v1.get("version").asInt());
        post(ADMIN,route,null,404);
        assertEquals(before.get("rules").size()+1,sync("one",true).get("rules").size());
        var update=Map.of("rule",v1,"reason","Confirm policy");
        var a=post(ADMIN,"drafts",update,200).at("/draft/id").asText();
        var b=post(ADMIN,"drafts",update,200).at("/draft/id").asText();
        assertEquals(2,post(ADMIN,"drafts/"+a+"/approve",null,200).get("version").asInt());
        post(ADMIN,"drafts/"+b+"/approve",null,409);
    }

    @Test void provisioningDoesNotRestoreRevokedDocumentCredentials() throws Exception {
        var store=host.getBean(PolicyStore.class);
        store.provisionDocumentKey(key);
        store.revoke(SERVICE);
        store.provisionDocumentKey(key);
        post(key,"sync",Map.of("instance","revoked","capabilities",Map.of()),401);
    }

    @Test void invalidOrUnavailableModelNeverPublishes() throws Exception {
        var initial=sync("one",true);
        mode.set(1);post(ADMIN,"drafts/groq",INTENT,400);
        mode.set(2);
        var throttled=HttpRequest.newBuilder(URI.create(url+"/shield/v1/drafts/groq"))
            .header("Authorization","Bearer "+ADMIN).header("Content-Type","application/json")
            .POST(HttpRequest.BodyPublishers.ofByteArray(JSON.writeValueAsBytes(INTENT))).build();
        var response=http.send(throttled,HttpResponse.BodyHandlers.discarding());
        assertEquals(429,response.statusCode());
        assertEquals("23",response.headers().firstValue("Retry-After").orElseThrow());
        mode.set(3);post(ADMIN,"drafts/groq",INTENT,502);
        mode.set(4);assertEquals("classification",post(ADMIN,"drafts/groq",INTENT,200).at("/missing/0").asText());
        assertEquals(initial,sync("one",true));
        assertTrue(host.getBean(PolicyStore.class).pending().isEmpty());
    }

    @Test @EnabledIfEnvironmentVariable(named="SHIELD_TEST_RABBIT_PORT",matches="[0-9]+")
    void brokerTriggersLocalReloadAndRedisBlocks51st() throws Exception {
        String redis=Objects.requireNonNull(System.getenv("SHIELD_TEST_REDIS_PORT"));
        try(var service=(ServletWebServerApplicationContext)new SpringApplicationBuilder(DocumentService.class)
            .run("--server.port=0","--spring-shield.host.enabled=false","--spring-shield.client.enabled=true",
                "--spring-shield.client.token="+key,"--spring-shield.client.host="+url,"--spring-shield.client.refresh=30s",
                "--spring-shield.plugins.document=true","--spring-shield.plugins.redis=true",
                "--spring.data.redis.host=127.0.0.1","--spring.data.redis.port="+redis,
                "--spring-shield.rabbit.enabled=true","--spring.rabbitmq.host=127.0.0.1",
                "--spring.rabbitmq.port="+System.getenv("SHIELD_TEST_RABBIT_PORT"))){
            var req=HttpRequest.newBuilder(URI.create("http://127.0.0.1:"+service.getWebServer().getPort()+"/download")).build();
            assertEquals(200,http.send(req,HttpResponse.BodyHandlers.ofString()).statusCode());
            var draft=post(ADMIN,"drafts/groq",INTENT,200).get("draft");
            post(ADMIN,"drafts/"+draft.get("id").asText()+"/approve",null,200);
            var client=service.getBean(ShieldClient.class);
            var probe=new Context("company","probe",ACTION,service.getBean(ContextResolver.class).resolve(null).facts());
            await().atMost(ofSeconds(8)).until(()->client.check(probe).evaluations().stream()
                .anyMatch(e->e.rule_id().equals(draft.at("/rule/id").asText())));
            var invalid=HttpRequest.newBuilder(req.uri().resolve("/unmapped")).build();
            assertEquals(403,http.send(invalid,HttpResponse.BodyHandlers.ofString()).statusCode());
            await().atMost(ofSeconds(5)).until(()->!host.getBean(PolicyStore.class).events(0).isEmpty());
            host.close();
            for(int i=1;i<=50;i++)assertEquals(200,http.send(req,HttpResponse.BodyHandlers.ofString()).statusCode(),"download "+i);
            assertEquals(403,http.send(req,HttpResponse.BodyHandlers.ofString()).statusCode());
        }
    }
}
