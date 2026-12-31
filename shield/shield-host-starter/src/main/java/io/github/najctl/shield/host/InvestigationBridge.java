package io.github.najctl.shield.host;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.amqp.core.Message;
import org.springframework.amqp.core.MessageDeliveryMode;
import org.springframework.amqp.core.MessageProperties;
import org.springframework.amqp.rabbit.connection.CorrelationData;
import org.springframework.amqp.rabbit.core.RabbitTemplate;

/** Publishes committed cases and stores reviewed reports before acknowledging their deliveries. */
final class InvestigationBridge implements AutoCloseable {
    private static final Logger LOG = LoggerFactory.getLogger(InvestigationBridge.class);
    private static final String INPUT = "shield.investigator.v2";
    private static final String REPORTS = "shield.admin.review.v1";
    private final PolicyStore store;
    private final ObjectMapper json;
    private final RabbitTemplate rabbit;
    private final java.util.concurrent.ScheduledExecutorService worker =
            Executors.newSingleThreadScheduledExecutor(Thread.ofPlatform().daemon(true).name("shield-investigations").factory());

    InvestigationBridge(PolicyStore store, ObjectMapper json, RabbitTemplate rabbit) {
        this.store = store;
        this.json = json;
        this.rabbit = rabbit;
        rabbit.setMandatory(true);
        worker.scheduleWithFixedDelay(this::cycle, 2, 2, TimeUnit.SECONDS);
    }

    private void cycle() {
        try {
            receiveReports();
            for (String id : store.pendingInvestigations()) {
                try {
                    var messages = store.export(id);
                    for (int index = 0; index < messages.size(); index++) {
                        var properties = new MessageProperties();
                        properties.setContentType(MessageProperties.CONTENT_TYPE_JSON);
                        properties.setDeliveryMode(MessageDeliveryMode.PERSISTENT);
                        properties.setCorrelationId(id);
                        properties.setMessageId(id + ":" + index);
                        var receipt = new CorrelationData(id + ":" + index);
                        rabbit.send("", INPUT, new Message(json.writeValueAsBytes(messages.get(index)), properties), receipt);
                        if (!receipt.getFuture().get(5, TimeUnit.SECONDS).isAck() || receipt.getReturned() != null) {
                            throw new IllegalStateException("Investigator queue did not confirm the message");
                        }
                    }
                    store.submittedInvestigation(id);
                    LOG.info("Published investigation {}", id);
                } catch (InterruptedException exception) {
                    Thread.currentThread().interrupt();
                    return;
                } catch (Exception exception) {
                    store.deferInvestigation(id);
                    LOG.warn("Investigation {} remains queued ({})", id, exception.getClass().getSimpleName());
                    break;
                }
            }
        } catch (RuntimeException exception) {
            LOG.warn("Investigation transport unavailable ({})", exception.getClass().getSimpleName());
        }
    }

    private void receiveReports() {
        rabbit.execute(channel -> {
            channel.queueDeclare(REPORTS, true, false, false, null);
            for (int i = 0; i < 10; i++) {
                var delivery = channel.basicGet(REPORTS, false);
                if (delivery == null) break;
                long tag = delivery.getEnvelope().getDeliveryTag();
                try {
                    var envelope = json.readTree(delivery.getBody());
                    var report = envelope.path("report");
                    String id = report.path("incident_id").asText("");
                    if (!"admin_review".equals(envelope.path("type").asText()) || !report.isObject()
                            || !id.matches("[a-f0-9-]{36}") || !store.hasInvestigation(id)
                            || !envelope.path("investigation_id").isTextual()
                            || !envelope.path("investigation_id").equals(report.path("investigation_id"))
                            || report.path("revision").asInt() != 1 || !report.path("review").isObject()
                            || !"enterprise-it-shield".equals(report.path("scope").path("application").asText())
                            || !store.event(id).context().company().equals(report.path("scope").path("company").asText())) {
                        LOG.warn("Unrecognized report on the dedicated Shield report queue");
                        channel.basicReject(tag, false);
                        continue;
                    }
                    store.saveReport(id, report);
                    channel.basicAck(tag, false);
                    LOG.info("Stored investigation report {}", id);
                } catch (com.fasterxml.jackson.core.JacksonException exception) {
                    LOG.warn("Malformed report on the dedicated Shield report queue");
                    channel.basicReject(tag, false);
                } catch (RuntimeException exception) {
                    channel.basicNack(tag, false, true);
                    throw exception;
                }
            }
            return null;
        });
    }

    @Override
    public void close() {
        worker.shutdownNow();
    }
}
