package io.github.najctl.shield.client;

import io.github.najctl.shield.api.Shield.*;
import io.github.najctl.shield.engine.Plugin;
import java.time.*;
import java.util.*;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.DefaultRedisScript;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration(proxyBeanMethods=false)
class ProtectionPlugins {
    @Bean
    @ConditionalOnProperty(name="spring-shield.plugins.document",havingValue="true")
    Plugin confidentialDocument() {
        return new Plugin() {
            public String name(){return "confidential";}
            public String type(){return "bool";}
            public Object read(Context c,Rule rule,int window) {
                var flag=c.facts().get("confidential");
                if(flag==null || !flag.isBoolean()) throw new IllegalStateException("Document classification missing");
                return flag.booleanValue();
            }
        };
    }

    @Bean
    @ConditionalOnProperty(name="spring-shield.plugins.calendar",havingValue="true")
    Plugin workCalendar(@Value("${spring-shield.plugins.zone}") String zone,
                        @Value("${spring-shield.plugins.open:09:00}") String open,
                        @Value("${spring-shield.plugins.close:17:00}") String close) {
        return calendar(Clock.system(ZoneId.of(zone)),LocalTime.parse(open),LocalTime.parse(close));
    }

    static Plugin calendar(Clock clock,LocalTime open,LocalTime close) {
        if(!open.isBefore(close)) throw new IllegalArgumentException("Expected daytime work hours");
        return new Plugin() {
            public String name(){return "outside_hours";}
            public String type(){return "bool";}
            public Object read(Context c,Rule rule,int window) {
                var now=ZonedDateTime.now(clock);
                return now.getDayOfWeek().getValue()>5 || now.toLocalTime().isBefore(open) || !now.toLocalTime().isBefore(close);
            }
        };
    }

    // Redis server time and a single script keep concurrent replicas on the same sliding window.
    static final DefaultRedisScript<Long> SLIDING=new DefaultRedisScript<>("""
        local t = redis.call('TIME')
        local now = tonumber(t[1])*1000 + math.floor(tonumber(t[2])/1000)
        redis.call('ZREMRANGEBYSCORE',KEYS[1],'-inf',now-tonumber(ARGV[1]))
        if redis.call('ZCARD',KEYS[1]) >= 100000 then return -1 end
        redis.call('ZADD',KEYS[1],now,ARGV[2])
        redis.call('PEXPIRE',KEYS[1],ARGV[1])
        return redis.call('ZCARD',KEYS[1])
        """,Long.class);

    @Bean
    @ConditionalOnProperty(name="spring-shield.plugins.redis",havingValue="true")
    Plugin requestCounter(StringRedisTemplate redis) {
        return new Plugin() {
            public String name(){return "request_count";}
            public String type(){return "int";}
            public Object read(Context c,Rule r,int window) {
                String key=String.join("/","shield",r.service(),c.company(),r.id(),Integer.toString(r.version()),c.actor());
                return redis.execute(SLIDING,List.of(key),Long.toString(window*1000L),UUID.randomUUID().toString());
            }
        };
    }
}
