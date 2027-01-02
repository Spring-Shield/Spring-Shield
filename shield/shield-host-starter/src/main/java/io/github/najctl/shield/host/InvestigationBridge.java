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
            store.expireInvestigations();
            receiveReports();
            for (var dispatch : store.pendingInvestigations()) {
                String id=dispatch.incident();
                try {
                    var messages = store.export(id);
                    for (int index = 0; index < messages.size(); index++) {
                        var properties = new MessageProperties();
                        properties.setContentType(MessageProperties.CONTENT_TYPE_JSON);
                        properties.setDeliveryMode(MessageDeliveryMode.PERSISTENT);
                        properties.setCorrelationId(id);
                        properties.setHeader("x-shield-dispatch",dispatch.generation());
                        properties.setMessageId(id + ":" + index);
                        var receipt = new CorrelationData(id + ":" + index);
                        rabbit.send("", INPUT, new Message(json.writeValueAsBytes(messages.get(index)), properties), receipt);
                        if (!receipt.getFuture().get(5, TimeUnit.SECONDS).isAck() || receipt.getReturned() != null) {
                            throw new IllegalStateException("Investigator queue did not confirm the message");
                        }
                    }
                    store.submittedInvestigation(dispatch);
                    LOG.info("Published investigation {}", id);
                } catch (InterruptedException exception) {
                    Thread.currentThread().interrupt();
                    return;
                } catch (Exception exception) {
                    store.deferInvestigation(dispatch);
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
                    if ("investigation_failed".equals(envelope.path("type").asText())) {
                        String id = caseId(envelope);
                        if (id == null || !envelope.path("kind").isTextual()) {
                            channel.basicReject(tag,false);
                            continue;
                        }
                        store.failInvestigation(id,0,envelope.path("kind").textValue(),envelope.path("provider_status").asInt(),envelope.path("retry_at").asLong());
                        channel.basicAck(tag,false);
                        LOG.info("Recorded investigation failure {}", id);
                        continue;
                    }
                    if ("investigation_status".equals(envelope.path("type").asText())) {
                        String id=caseId(envelope);
                        int generation=envelope.path("dispatch").asInt(-1);
                        int providerStatus=envelope.path("provider_status").asInt();
                        String status=envelope.path("status").asText();
                        if (id==null || generation<0) {
                            channel.basicReject(tag,false);
                            continue;
                        }
                        switch (status) {
                            case "working" -> store.progressInvestigation(id,generation,null,providerStatus);
                            case "waiting_retry" -> {
                                long retryAt=envelope.path("retry_at").asLong();
                                if (retryAt<=0) {
                                    channel.basicReject(tag,false);
                                    continue;
                                }
                                store.progressInvestigation(id,generation,retryAt,providerStatus);
                            }
                            case "failed" -> store.failInvestigation(id,generation,envelope.path("kind").asText(),providerStatus,envelope.path("retry_at").asLong());
                            default -> {
                                channel.basicReject(tag,false);
                                continue;
                            }
                        }
                        channel.basicAck(tag,false);
                        continue;
                    }
                    var report = envelope.path("report");
                    String id = caseId(report);
                    if (!"admin_review".equals(envelope.path("type").asText()) || !report.isObject()
                            || id == null
                            || !envelope.path("investigation_id").isTextual()
                            || !envelope.path("investigation_id").equals(report.path("investigation_id"))
                            || !report.path("review").isObject()) {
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

    private String caseId(com.fasterxml.jackson.databind.JsonNode record) {
        String id=record.path("incident_id").asText("");
        var scope=record.path("scope");
        if (!id.matches("[a-f0-9-]{36}") || record.path("revision").asInt()!=1
                || !store.hasInvestigation(id)
                || !store.eventApplication(id).equals(scope.path("application").asText())
                || !store.event(id).context().company().equals(scope.path("company").asText())) return null;
        return id;
    }

    @Override
    public void close() {
        worker.shutdownNow();
    }
}
