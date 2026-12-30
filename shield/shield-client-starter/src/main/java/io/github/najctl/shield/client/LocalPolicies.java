package io.github.najctl.shield.client;

import io.github.najctl.shield.api.Shield.*;
import io.github.najctl.shield.engine.*;
import io.github.najctl.shield.engine.Distribution.*;
import java.io.IOException;
import java.time.*;
import java.util.*;
import java.util.concurrent.*;
import java.util.function.LongSupplier;

final class LocalPolicies implements AutoCloseable {
    interface Fetch { Snapshot get(Registration request) throws IOException,InterruptedException; }
    private record State(Snapshot snapshot,LocalEngine engine,long received) {}
    private volatile State current;
    private final Map<String,Plugin> plugins=new HashMap<>();
    private final Registration registration;
    private final ScheduledExecutorService scheduler=Executors.newSingleThreadScheduledExecutor(
        Thread.ofPlatform().name("shield-policy-sync").daemon(true).factory());
    private final Fetch fetch;
    private final LongSupplier time;
    private final long maxAge;
    private static final org.slf4j.Logger LOG=org.slf4j.LoggerFactory.getLogger(LocalPolicies.class);

    LocalPolicies(List<Plugin> installed,Fetch fetch,LongSupplier time,Duration maxAge) {
        this.fetch=fetch;
        this.time=time;
        this.maxAge=maxAge.toNanos();
        var available=new TreeMap<String,String>();
        for(var p:installed) {
            if(!CelPolicy.validCapability(p.name(),p.type()) || plugins.put(p.name(),p)!=null)
                throw new IllegalArgumentException("Invalid or duplicate plugin");
            available.put(p.name(),p.type());
        }
        registration=new Registration(UUID.randomUUID().toString(),Map.copyOf(available));
    }

    void start(Duration refresh) {
        if(refresh.toMillis()<500 || refresh.toSeconds()>30 || refresh.toNanos()>=maxAge)
            throw new IllegalArgumentException("Refresh must be 500ms to 30s and below max age");
        refresh();
        scheduler.scheduleWithFixedDelay(this::refresh,refresh.toMillis(),refresh.toMillis(),TimeUnit.MILLISECONDS);
    }

    synchronized void refresh() {
        try {
            long started=time.getAsLong();
            Snapshot next=fetch.get(registration);
            State old=current;
            LocalEngine engine=old!=null && old.snapshot().equals(next)?old.engine():new LocalEngine(next,plugins);
            current=new State(next,engine,started);
        } catch(ShieldClient.Revoked e) {
            current=null;
            LOG.warn("Shield credential rejected. Local checks suspended.");
        } catch(InterruptedException e) {
            Thread.currentThread().interrupt();
        } catch(Exception e) {
            LOG.warn("Cannot refresh Shield policies. Last valid snapshot expires at the configured max age.");
        }
    }

    Decision check(Context context) throws IOException {
        State state=current;
        if(state==null || time.getAsLong()-state.received()>=maxAge) throw new IOException("Shield policy unavailable or expired");
        return state.engine().check(context);
    }

    public void close(){scheduler.shutdownNow();}
}
