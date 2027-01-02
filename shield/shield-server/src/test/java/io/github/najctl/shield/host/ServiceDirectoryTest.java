package io.github.najctl.shield.host;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.najctl.shield.engine.Distribution.Registration;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Instant;
import java.util.Map;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.springframework.transaction.support.TransactionTemplate;
import static org.junit.jupiter.api.Assertions.*;

class ServiceDirectoryTest {
    @TempDir Path directory;

    @Test void lastSeenSurvivesHeartbeatPruningAndOnlyFreshPlatformEvidenceConfirmsCrash() throws Exception {
        var ds=new DriverManagerDataSource("jdbc:h2:mem:"+UUID.randomUUID()+";DB_CLOSE_DELAY=-1","sa","");
        var jdbc=new JdbcTemplate(ds);
        var json=new ObjectMapper();
        var store=new PolicyStore(jdbc,json,new TransactionTemplate(new DataSourceTransactionManager(ds)));
        store.register("document-service","document-key");
        store.register("it-support-service","support-key");
        var lifecycle=directory.resolve("lifecycle.json");
        var view=new ServiceDirectory(store,json,lifecycle.toString());

        store.heartbeat("document-service",new Registration("document-one",Map.of()));
        assertEquals("connected",view.detail("document-service").service().status());
        long old=Instant.now().minusSeconds(100).toEpochMilli();
        jdbc.update("update ss_cap set seen=? where service='document-service'",old);
        jdbc.update("update ss_service_seen set seen=? where service='document-service'",old);
        store.heartbeat("it-support-service",new Registration("support-one",Map.of()));
        var disconnected=view.detail("document-service").service();
        assertEquals(Instant.ofEpochMilli(old).toString(),disconnected.lastSeen());
        assertEquals("disconnected",disconnected.status());

        long crashAt=Instant.now().minusSeconds(1).toEpochMilli();
        var crash=Map.of("document-service",Map.of("state","crashed","reason","out-of-memory","finishedAt",crashAt));
        Files.writeString(lifecycle,json.writeValueAsString(Map.of("observedAt",crashAt,"services",crash)));
        assertEquals("crashed",view.detail("document-service").service().status());

        Files.writeString(lifecycle,json.writeValueAsString(Map.of("observedAt",old,"services",crash)));
        assertEquals("disconnected",view.detail("document-service").service().status());
        Files.writeString(lifecycle,json.writeValueAsString(Map.of("observedAt",crashAt,"services",crash)));
        store.heartbeat("document-service",new Registration("document-two",Map.of()));
        assertEquals("connected",view.detail("document-service").service().status());
    }
}
