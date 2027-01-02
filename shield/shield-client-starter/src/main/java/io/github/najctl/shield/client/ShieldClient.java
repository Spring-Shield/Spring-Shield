package io.github.najctl.shield.client;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.najctl.shield.api.Shield.*;
import java.io.IOException;
import java.net.URI;
import java.net.http.*;
import java.time.Duration;
import java.util.*;
import java.util.concurrent.*;
import io.github.najctl.shield.engine.Plugin;
import io.github.najctl.shield.engine.Distribution.*;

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

    private LocalPolicies local;
    private static final org.slf4j.Logger LOG=org.slf4j.LoggerFactory.getLogger(ShieldClient.class);
    private final ThreadPoolExecutor audit=new ThreadPoolExecutor(1,1,20,TimeUnit.SECONDS,
        new ArrayBlockingQueue<>(256),Thread.ofPlatform().name("shield-block-log").daemon(true).factory(),
        (job,pool)->LOG.warn("Shield block log queue full. Observation dropped."));
    private boolean reportRequired;
    void reportRequired(boolean enabled) { reportRequired=enabled; }
    private boolean reportBlocks;
    void reportBlocks(boolean enabled){reportBlocks=enabled;}

    // Keep logging off the request thread. Do not send arbitrary headers or bodies.
    private void report(Context context,Decision result) {
        try {
            byte[] body=json.writeValueAsBytes(new Observation(context,result));
            if(body.length>131072) { LOG.warn("Shield observation too large"); return; }
            audit.execute(()->{
                try {
                    var request=HttpRequest.newBuilder(endpoint.resolve("observations")).timeout(timeout)
                        .header("Authorization","Bearer "+token).header("Content-Type","application/json")
                        .POST(HttpRequest.BodyPublishers.ofByteArray(body)).build();
                    if(http.send(request,HttpResponse.BodyHandlers.discarding()).statusCode()!=204)
                        LOG.warn("Shield observation rejected");
                } catch(InterruptedException ex){Thread.currentThread().interrupt();}
                catch(Exception ex){LOG.warn("Shield observation delivery failed");}
            });
        } catch(IOException ex){LOG.warn("Unable to encode Shield observation");}
    }
    static final class Revoked extends IOException {}

    void startLocal(List<Plugin> plugins,Duration refresh,Duration maxAge) {
        local=new LocalPolicies(plugins,this::sync,System::nanoTime,maxAge);
        local.start(refresh);
    }

    void refresh(){ if(local!=null) local.refresh(); }

    private Snapshot sync(Registration registration) throws IOException,InterruptedException {
        var request=HttpRequest.newBuilder(endpoint.resolve("sync")).timeout(timeout)
            .header("Authorization","Bearer "+token).header("Content-Type","application/json")
            .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(registration))).build();
        var reply=http.send(request,HttpResponse.BodyHandlers.ofByteArray());
        if(reply.statusCode()==401 || reply.statusCode()==403) throw new Revoked();
        if(reply.statusCode()!=200) throw new IOException("Shield sync failed");
        return json.readValue(reply.body(),Snapshot.class);
    }

    public Decision check(Context context) throws IOException, InterruptedException {
        if(local!=null) {
            Decision result=local.check(context);
            if (result.decision().equals("block")) {
                if (reportRequired) {
                    var request=HttpRequest.newBuilder(endpoint.resolve("observations")).timeout(timeout)
                        .header("Authorization","Bearer "+token).header("Content-Type","application/json")
                        .POST(HttpRequest.BodyPublishers.ofByteArray(json.writeValueAsBytes(new Observation(context,result)))).build();
                    if(http.send(request,HttpResponse.BodyHandlers.discarding()).statusCode()!=204)
                        throw new IOException("Shield could not persist the blocked request");
                } else if (reportBlocks) report(context,result);
            }
            return result;
        }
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

    @Override public void close() { if(local!=null) local.close(); audit.shutdownNow(); http.close(); }
}
