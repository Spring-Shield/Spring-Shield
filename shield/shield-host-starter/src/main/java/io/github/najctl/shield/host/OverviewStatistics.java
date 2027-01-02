package io.github.najctl.shield.host;

import io.github.najctl.shield.api.Shield.Context;
import io.github.najctl.shield.api.Shield.Rule;
import java.time.DateTimeException;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.time.temporal.ChronoUnit;
import java.time.temporal.TemporalAdjusters;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowCallbackHandler;
import org.springframework.web.server.ResponseStatusException;

import static java.time.DayOfWeek.MONDAY;

final class OverviewStatistics {
    record Bucket(String startsAt, long blocks) {}
    record Rank(String key, String label, long blocks) {}
    record Data(String period, String start, String checkedAt, long blockedToday, long blockedThisWeek,
                long recordedRequests, long blockedInPeriod, List<Bucket> timeline,
                List<Rank> services, List<Rank> rules, List<Rank> sources) {}
    private record Source(String key, String label) {}

    static Data read(JdbcTemplate db, List<Rule> rules, Function<String, PolicyStore.Event> decode,
                     String period, String timeZone, Instant now) {
        ZoneId zone;
        try {
            zone = ZoneId.of(timeZone);
        } catch (DateTimeException error) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Choose a valid time zone");
        }
        int slots = switch (period) {
            case "24h" -> 24;
            case "7d" -> 7;
            case "30d" -> 30;
            default -> throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Choose a valid time range");
        };

        boolean hourly = "24h".equals(period);
        var date = now.atZone(zone).toLocalDate();
        Instant today = date.atStartOfDay(zone).toInstant();
        Instant week = date.with(TemporalAdjusters.previousOrSame(MONDAY)).atStartOfDay(zone).toInstant();
        ZonedDateTime start = hourly ? now.minus(Duration.ofHours(24)).atZone(zone)
            : date.minusDays(slots - 1L).atStartOfDay(zone);
        var earliest = start.toInstant().isBefore(week) ? start.toInstant() : week;

        long[] timeline = new long[slots];
        var serviceCounts = new HashMap<String, Long>();
        var ruleCounts = new HashMap<String, Long>();
        var sources = new HashMap<String, Long>();
        var sourceLabels = new HashMap<String, String>();
        long[] calendar = new long[2];
        db.query("""
            select created,payload from ss_event
            where block_decision=true and created>=? and created<=?
            """, (RowCallbackHandler) row -> {
                Instant when = Instant.ofEpochMilli(row.getLong("created"));
                if (!when.isBefore(today)) calendar[0]++;
                if (!when.isBefore(week)) calendar[1]++;
                if (when.isBefore(start.toInstant())) return;

                var event = decode.apply(row.getString("payload"));
                long bucket = hourly ? Duration.between(start.toInstant(), when).toHours()
                    : ChronoUnit.DAYS.between(start.toLocalDate(), when.atZone(zone).toLocalDate());
                timeline[Math.min(slots - 1, (int) bucket)]++;
                serviceCounts.merge(event.service(), 1L, Long::sum);
                event.result().evaluations().stream().filter(e -> e.decisive() && e.rule_id() != null)
                    .map(e -> e.rule_id()).distinct().forEach(id -> ruleCounts.merge(id, 1L, Long::sum));
                var source = source(event.context());
                if (source != null) {
                    sources.merge(source.key(), 1L, Long::sum);
                    if (source.label() != null) sourceLabels.put(source.key(), source.label());
                }
            }, earliest.toEpochMilli(), now.toEpochMilli());

        var labels = rules.stream().collect(Collectors.toMap(Rule::id, Rule::label));
        var buckets = new ArrayList<Bucket>(slots);
        long blocks = 0;
        for (int index = 0; index < slots; index++) {
            var boundary = hourly ? start.plusHours(index) : start.plusDays(index);
            buckets.add(new Bucket(boundary.toInstant().toString(), timeline[index]));
            blocks += timeline[index];
        }
        var recorded = db.queryForObject("select count(*) from ss_event where created>=? and created<=?",
            Long.class, start.toInstant().toEpochMilli(), now.toEpochMilli());
        return new Data(period, start.toInstant().toString(), now.toString(), calendar[0], calendar[1],
            recorded, blocks, buckets, rank(serviceCounts, Map.of()), rank(ruleCounts, labels), rank(sources, sourceLabels));
    }

    private static Source source(Context context) {
        if (context == null) return null;
        String actor = context.actor();
        String label = fact(context, "actor_display_name");
        if (label.isBlank()) label = fact(context, "actor_username");
        if (label.matches("(?i)[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")) label = "";
        if (actor != null && !actor.isBlank() && !"anonymous".equalsIgnoreCase(actor)) {
            if (label.isBlank() && actor.matches("(?i)[a-z][a-z0-9._@-]{1,95}") &&
                !actor.matches("(?i)[a-f0-9]{12,}|[a-z]+-\\d+|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")) label = actor;
            return new Source(context.company() + "/" + actor, label.isBlank() ? null : label);
        }
        String ip = fact(context, "client_ip");
        if (ip.isBlank()) ip = fact(context, "remote_ip");
        if (ip.matches("(?:[0-9]{1,3}\\.){3}[0-9]{1,3}|[0-9a-fA-F:]{2,45}:[0-9a-fA-F:]{0,45}"))
            return new Source(ip, ip);
        return null;
    }

    private static String fact(Context context, String field) {
        var value = context.facts() == null ? null : context.facts().get(field);
        return value != null && value.isTextual() ? value.asText().strip() : "";
    }

    private static List<Rank> rank(Map<String, Long> counts, Map<String, String> labels) {
        return counts.entrySet().stream()
            .sorted(Map.Entry.<String, Long>comparingByValue(Comparator.reverseOrder()).thenComparing(Map.Entry.comparingByKey()))
            .limit(8).map(entry -> new Rank(entry.getKey(), labels.get(entry.getKey()), entry.getValue())).toList();
    }
}
