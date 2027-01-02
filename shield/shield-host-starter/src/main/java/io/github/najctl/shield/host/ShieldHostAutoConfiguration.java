package io.github.najctl.shield.host;

import java.net.URI;
import io.github.najctl.shield.engine.Distribution;
import org.springframework.amqp.core.FanoutExchange;
import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.beans.factory.ObjectProvider;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

@AutoConfiguration
@ConditionalOnProperty(name="spring-shield.host.enabled", havingValue="true")
public class ShieldHostAutoConfiguration {
    @Bean
    PolicyStore shieldPolicyStore(JdbcTemplate jdbc, ObjectMapper mapper, TransactionTemplate tx,
                                  @Value("${spring-shield.host.document-token:}") String documentToken,
                                  @Value("${spring-shield.host.application-token:}") String applicationToken,
                                  Environment environment) throws Exception {
        var store = new PolicyStore(jdbc, mapper, tx);
        if (!applicationToken.isBlank()) store.provisionEnterpriseApplication(applicationToken);
        if (!documentToken.isBlank()) store.provisionDocumentKey(documentToken);
        provisionService(store, environment, "support", "it-support-service");
        provisionService(store, environment, "equipment", "equipment-service");
        provisionService(store, environment, "software", "software-access-service");
        provisionService(store, environment, "finance", "finance-service");
        provisionService(store, environment, "notification", "notification-service");
        provisionService(store, environment, "supplier", "supplier-service");
        provisionService(store, environment, "purchasing", "purchasing-service");
        provisionService(store, environment, "audit", "audit-service");
        provisionService(store, environment, "company", "company-employee-service");
        return store;
    }

    private void provisionService(PolicyStore store, Environment environment, String key, String service)
            throws Exception {
        String token = environment.getProperty("spring-shield.host." + key + "-token", "");
        if (token.isBlank()) return;
        store.provisionService(service, token);
        store.installCoverage("/shield-" + key + "-policies.json");
    }

    @Bean
    GroqBuilder groqBuilder(ObjectMapper mapper,@Value("${GROQ_API_KEY:}") String key,
                            @Value("${spring-shield.host.groq-model:openai/gpt-oss-20b}") String model) {
        return new GroqBuilder(mapper,key,model,URI.create("https://api.groq.com/openai/v1/chat/completions"));
    }

    @Bean
    @ConditionalOnProperty(name="spring-shield.rabbit.enabled",havingValue="true")
    FanoutExchange shieldPolicyExchange() { return new FanoutExchange(Distribution.EXCHANGE); }

    @Bean
    RuleWorkflow shieldWorkflow(PolicyStore store,GroqBuilder builder,ObjectMapper mapper,
                                ObjectProvider<RabbitTemplate> rabbit,@Value("${spring-shield.rabbit.enabled:false}") boolean enabled) {
        return new RuleWorkflow(store,builder,mapper,()->{
            if (!enabled) return;
            try { rabbit.getObject().convertAndSend(Distribution.EXCHANGE,"","refresh"); }
            catch (RuntimeException failure) {
                org.slf4j.LoggerFactory.getLogger(RuleWorkflow.class).warn("Policy saved. RabbitMQ unavailable, clients will poll.");
            }
        });
    }

    @Bean
    @ConditionalOnProperty(name="spring-shield.investigation.enabled",havingValue="true")
    InvestigationBridge shieldInvestigationBridge(PolicyStore store, ObjectMapper json, RabbitTemplate rabbit) {
        return new InvestigationBridge(store,json,rabbit);
    }

    @Bean
    ShieldController shieldController(PolicyStore store, @Value("${spring-shield.host.admin-token}") String token, RuleWorkflow workflow,
                                      @Value("${spring-shield.investigation.enabled:false}") boolean investigate,
                                      @Value("${spring-shield.host.lifecycle-file:}") String lifecycleFile,
                                      ObjectMapper mapper) {
        var controller=new ShieldController(store, token, workflow);
        controller.investigate(investigate);
        controller.directory(new ServiceDirectory(store,mapper,lifecycleFile));
        return controller;
    }
}
