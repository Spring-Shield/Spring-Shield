package io.github.najctl.shield.client;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.najctl.shield.api.Shield.*;
import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.Set;

public final class ShieldClient implements AutoCloseable {
    private final HttpClient http;
    private final ObjectMapper json = new ObjectMapper();
    private final URI endpoint;
    private final String token;
    private final Duration timeout;

    public ShieldClient(URI host, String serviceToken, Duration timeout) {
        if (host.getHost() == null || host.getUserInfo() != null || host.getQuery()!=null || host.getFragment()!=null ||
            !Set.of("", "/").contains(host.getPath()) || !("https".equals(host.getScheme()) ||
            ("http".equals(host.getScheme()) && Set.of("localhost","127.0.0.1","[::1]").contains(host.getHost()))))
            throw new IllegalArgumentException("Use a Shield HTTPS origin or local HTTP");
        if (!serviceToken.matches("[a-f0-9]{64}")) throw new IllegalArgumentException("Invalid Shield service token");
        this.endpoint = host.resolve("/shield/v1/evaluate");
        this.token = serviceToken;
        this.timeout = timeout;
        this.http = HttpClient.newBuilder().connectTimeout(timeout).followRedirects(HttpClient.Redirect.NEVER).build();
    }

    public Decision check(Context context) throws IOException, InterruptedException {
        var request = HttpRequest.newBuilder(endpoint).timeout(timeout)
            .header("Authorization", "Bearer " + token).header("Content-Type", "application/json")
            .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(context))).build();
        var reply = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
        if (reply.statusCode() != 200) throw new IOException("Shield HTTP " + reply.statusCode());
        Decision d = json.readValue(reply.body(), Decision.class);
        if (d == null || d.incidentId() == null || !d.incidentId().matches("[0-9a-f-]{36}") ||
            !("block".equals(d.decision()) || "allow".equals(d.decision())) ||
            d.evaluations() == null || d.evaluations().isEmpty() ||
            ("allow".equals(d.decision()) && d.evaluations().stream().anyMatch(e ->
                e == null || e.decisive() || !"allow".equals(e.result()) || e.version()<1 || e.rule_id()==null)))
            throw new IOException("Invalid Shield decision");
        return d;
    }

    @Override public void close() { http.close(); }
}
