package io.github.najctl.shield.client;

import jakarta.servlet.*;
import jakarta.servlet.http.*;
import java.io.IOException;
import java.net.URI;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.web.filter.OncePerRequestFilter;

@org.springframework.context.annotation.Import({ProtectionPlugins.class,PolicyListener.class})
@AutoConfiguration
@ConditionalOnProperty(name="spring-shield.client.enabled", havingValue="true")
public class ShieldClientAutoConfiguration {
    @Bean
    ShieldClient shieldClient(@Value("${spring-shield.client.host}") URI host,
                              @Value("${spring-shield.client.token}") String token,
                              @Value("${spring-shield.client.timeout:2s}") Duration timeout,
                              @Value("${spring-shield.client.report-blocks:true}") boolean reportBlocks,
                              @Value("${spring-shield.client.report-required:false}") boolean reportRequired,
                              @Value("${spring-shield.client.local:true}") boolean local,
                              @Value("${spring-shield.client.refresh:15s}") Duration refresh,
                              @Value("${spring-shield.client.max-age:60s}") Duration maxAge,
                              org.springframework.beans.factory.ObjectProvider<io.github.najctl.shield.engine.Plugin> plugins) {
        var client=new ShieldClient(host, token, timeout);
        client.reportBlocks(reportBlocks);
        client.reportRequired(reportRequired);
        if(local) client.startLocal(plugins.orderedStream().toList(),refresh,maxAge);
        return client;
    }

    @Bean
    public FilterRegistrationBean<OncePerRequestFilter> shieldFilter(ShieldClient client, ContextResolver resolver) {
        var filter = new OncePerRequestFilter() {
            @Override protected void doFilterInternal(HttpServletRequest req, HttpServletResponse res, FilterChain chain)
                    throws IOException, ServletException {
                if (!resolver.applies(req)) { chain.doFilter(req, res); return; }
                try {
                    var context = resolver.resolve(req);
                    if (context == null) { res.setStatus(403); return; }
                    var result = client.check(context);
                    res.setHeader("X-Shield-Incident", result.incidentId());
                    if (!"allow".equals(result.decision())) { res.setStatus(403); return; }
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    res.setStatus(503);
                    return;
                } catch (IOException | RuntimeException e) {
                    res.setStatus(503);
                    return;
                }
                chain.doFilter(req, res);
            }
        };
        var registration = new FilterRegistrationBean<OncePerRequestFilter>(filter);
        registration.setName("springShield");
        registration.setOrder(0);
        registration.setDispatcherTypes(DispatcherType.REQUEST);
        registration.addUrlPatterns("/*");
        return registration;
    }
}
