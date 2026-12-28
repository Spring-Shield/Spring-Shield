package io.github.najctl.shield.host;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;

@AutoConfiguration
@ConditionalOnProperty(name="spring-shield.host.enabled", havingValue="true")
public class ShieldHostAutoConfiguration {
    @Bean
    PolicyStore shieldPolicyStore(JdbcTemplate jdbc, ObjectMapper mapper, TransactionTemplate tx) throws Exception {
        return new PolicyStore(jdbc, mapper, tx);
    }

    @Bean
    ShieldController shieldController(PolicyStore store, @Value("${spring-shield.host.admin-token}") String token) {
        return new ShieldController(store, token);
    }
}
