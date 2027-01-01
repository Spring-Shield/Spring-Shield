package io.github.najctl.shield.client;

import io.github.najctl.shield.engine.*;
import io.github.najctl.shield.engine.Distribution.Snapshot;
import io.github.najctl.shield.api.Shield.*;
import com.fasterxml.jackson.databind.*;
import java.io.IOException;
import java.time.*;
import java.util.*;
import java.util.concurrent.atomic.*;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.data.redis.connection.lettuce.LettuceConnectionFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import static org.junit.jupiter.api.Assertions.*;

class LocalPoliciesTest {
    final ObjectMapper json=new ObjectMapper();
    final Rule base=new Rule("READ",1,"document-service","documents.download","Owner",
        new Check("owner","eq",json.valueToTree(true)),true,false);
    final Rule guard=new Rule("LIMIT",1,base.service(),base.action(),"Confidential download limit",
        new Check("deny","cel",json.valueToTree(Map.of("expression","confidential && outside_hours && request_count > 50",
        "inputs",Map.of("confidential","bool","outside_hours","bool","request_count","int"),
        "countWhen","confidential","windowSeconds",600))),true,false);
    final Snapshot snapshot=new Snapshot(base.service(),List.of(base,guard));
    final Context ctx=new Context("company","actor",base.action(),
        Map.of("owner",json.valueToTree(true),"confidential",json.valueToTree(true)));

    Plugin calendar(String time) {
        return ProtectionPlugins.calendar(Clock.fixed(Instant.parse(time),ZoneOffset.UTC),LocalTime.of(9,0),LocalTime.of(17,0));
    }
    Plugin counter(AtomicLong calls) {
        return new Plugin(){
            public String name(){return "request_count";}
            public String type(){return "int";}
            public Object read(Context c,Rule r,int seconds){assertEquals(600,seconds);return calls.incrementAndGet();}
        };
    }
    LocalEngine engine(Plugin counter,Plugin calendar) {
        return new LocalEngine(snapshot, Map.of("request_count",counter,"outside_hours",calendar,
            "confidential",new ProtectionPlugins().confidentialDocument()));
    }

    @Test void outsideHoursBoundaryAndBaseline() {
        var calls=new AtomicLong();
        var engine=engine(counter(calls),calendar("2026-06-01T17:00:00Z"));
        var ordinary=new Context("company","actor",base.action(),Map.of("owner",json.valueToTree(true),"confidential",json.valueToTree(false)));
        var excluded = engine.check(ordinary);
        assertEquals("allow",excluded.decision());
        assertNull(excluded.evaluations().getLast().request_count_evidence());
        assertEquals("block",engine.check(new Context("company","actor","unmapped",ctx.facts())).decision());
        assertEquals("block",engine.check(new Context("company","actor",base.action(),Map.of())).decision());
        assertEquals(0,calls.get());
        for(int i=1;i<=50;i++) assertEquals("allow",engine.check(ctx).decision());
        var denied=engine.check(ctx);
        assertEquals("block",denied.decision());
        assertTrue(denied.evaluations().getLast().decisive());
        assertEquals(new RequestCount(51, 600), denied.evaluations().getLast().request_count_evidence());
        assertEquals("allow",engine(counter(calls),calendar("2026-06-01T09:00:00Z")).check(ctx).decision());
        assertEquals("block",engine(counter(calls),calendar("2026-06-06T12:00:00Z")).check(ctx).decision());
    }

    @Test void invalidOrMissingPluginCannotAllow() {
        assertEquals("block",new LocalEngine(snapshot,Map.of()).check(ctx).decision());
        var e=engine(counter(new AtomicLong(-1)),calendar("2026-06-01T21:00:00Z"));
        assertEquals("block",e.check(ctx).decision());
        assertEquals("block",e.check(new Context("company","actor",base.action(),Map.of("owner",json.valueToTree(true)))).decision());
        assertThrows(IllegalArgumentException.class,()->new LocalPolicies(List.of(counter(new AtomicLong()),counter(new AtomicLong())),
            req->snapshot,System::nanoTime,Duration.ofSeconds(5)));
    }

    @Test void cacheSurvivesBriefOutageButExpiresAndRevocationIsImmediateOnSync() throws Exception {
        var time=new AtomicLong();
        var next=new AtomicInteger();
        try(var local=new LocalPolicies(List.of(),r->switch(next.getAndIncrement()){
            case 1 -> throw new IOException();
            case 3 -> throw new ShieldClient.Revoked();
            default -> new Snapshot(base.service(),List.of(base));
        },time::get,Duration.ofNanos(20))){
            assertThrows(IOException.class,()->local.check(ctx));
            local.refresh();local.refresh();
            assertEquals("allow",local.check(ctx).decision());
            time.set(20);
            assertThrows(IOException.class,()->local.check(ctx));
            local.refresh();local.refresh();
            assertThrows(IOException.class,()->local.check(ctx));
        }
    }

    @Test @EnabledIfEnvironmentVariable(named="SHIELD_TEST_REDIS_PORT",matches="[0-9]+")
    void redisWindowAndTenantIsolation() throws Exception {
        var factory=new LettuceConnectionFactory("127.0.0.1",Integer.parseInt(System.getenv("SHIELD_TEST_REDIS_PORT")));
        factory.afterPropertiesSet();
        try {
            Plugin redis=new ProtectionPlugins().requestCounter(new StringRedisTemplate(factory));
            var unique=new Context("test",UUID.randomUUID().toString(),ctx.action(),ctx.facts());
            assertEquals(1L,redis.read(unique,guard,1));
            assertEquals(2L,redis.read(unique,guard,1));
            assertEquals(1L,redis.read(new Context("other",unique.actor(),ctx.action(),ctx.facts()),guard,1));
            Thread.sleep(1100);
            assertEquals(1L,redis.read(unique,guard,1));
        } finally { factory.destroy(); }
    }
}
