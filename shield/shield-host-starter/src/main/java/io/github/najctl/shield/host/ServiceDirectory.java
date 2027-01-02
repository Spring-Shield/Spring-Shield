package io.github.najctl.shield.host;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.github.najctl.shield.api.Shield.Rule;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

final class ServiceDirectory {
    record Service(String service,String application,String status,String lastSeen,int connectedInstances,
                   long activeRules,long rules,long recentBlocks,String statusDetail) {}
    record Directory(String checkedAt,List<Service> services) {}
    record Detail(Service service,List<Rule> rules,List<PolicyStore.Event> recentBlocks) {}
    private final PolicyStore store;
    private final ObjectMapper json;
    private final Path lifecycleFile;

    ServiceDirectory(PolicyStore store,ObjectMapper json,String lifecycleFile) {
        this.store=store;
        this.json=json;
        this.lifecycleFile=lifecycleFile.isBlank()?null:Path.of(lifecycleFile);
    }

    Directory list() {
        var now=Instant.now();
        return new Directory(now.toString(),services(now,store.current()));
    }

    Detail detail(String name) {
        var rules=store.current();
        var match=services(Instant.now(),rules).stream().filter(s->s.service().equals(name)).findFirst()
            .orElseThrow(()->new ResponseStatusException(HttpStatus.NOT_FOUND,"Service is no longer registered"));
        return new Detail(match,rules.stream().filter(r->applies(r,name,match.application())).toList(),
            store.serviceBlocks(name,match.application()));
    }

    private List<Service> services(Instant now,List<Rule> rules) {
        var snapshot=runtimeSnapshot(now);
        return store.serviceActivity(now.toEpochMilli()-PolicyStore.HEARTBEAT_FRESH_MS,now.minus(Duration.ofDays(7)).toEpochMilli())
            .stream().map(s->{
                var applicable=rules.stream().filter(r->applies(r,s.service(),s.application())).toList();
                var runtime=PolicyStore.DEFAULT_APPLICATION.equals(s.application())&&snapshot!=null?snapshot.path(s.service()):null;
                String state="disconnected";
                String explanation=s.lastSeen()==null?"No connection has been recorded yet.":"Shield has not heard from this service recently.";
                if(s.connectedInstances()>1 || (s.connectedInstances()>0 && (runtime==null || !runtime.path("finishedAt").canConvertToLong()
                    || s.lastSeen()>runtime.path("finishedAt").asLong()))) {
                    state="connected";
                    explanation="Shield received a recent check-in.";
                } else if(runtime!=null && runtime.path("finishedAt").canConvertToLong()) {
                    if("crashed".equals(runtime.path("state").asText())) {
                        state="crashed";
                        explanation="out-of-memory".equals(runtime.path("reason").asText())
                            ?"Docker recorded that the service ran out of memory."
                            :"Docker recorded an unexpected process exit.";
                    } else if("stopped".equals(runtime.path("state").asText())) {
                        explanation="Docker reports that this service is stopped.";
                    }
                }
                return new Service(s.service(),s.application(),state,s.lastSeen()==null?null:Instant.ofEpochMilli(s.lastSeen()).toString(),
                    "connected".equals(state)?s.connectedInstances():0,applicable.stream().filter(Rule::enabled).count(),
                    applicable.size(),s.recentBlocks(),explanation);
            }).toList();
    }

    private static boolean applies(Rule rule,String service,String application) {
        return rule.service().equals(service)||
            (PolicyStore.DEFAULT_APPLICATION.equals(application)&&"*".equals(rule.service()));
    }

    private JsonNode runtimeSnapshot(Instant now) {
        if(lifecycleFile==null)return null;
        try {
            if(Files.size(lifecycleFile)>65_536)return null;
            try(var input=Files.newInputStream(lifecycleFile)) {
                var root=json.readTree(input.readNBytes(65_537));
                if(root==null||!root.path("observedAt").canConvertToLong())return null;
                var age=now.toEpochMilli()-root.path("observedAt").asLong();
                return age>=-5_000&&age<=30_000?root.path("services"):null;
            }
        } catch(IOException ignored) {
            // With no fresh platform data, only actual Shield check-ins determine the state.
            return null;
        }
    }
}
