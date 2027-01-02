package io.github.najctl.shield.host;

import io.github.najctl.shield.engine.Distribution.*;
import org.springframework.http.ResponseEntity;

import io.github.najctl.shield.api.Shield.*;
import java.security.*;
import java.util.*;
import static java.nio.charset.StandardCharsets.UTF_8;
import org.springframework.dao.DuplicateKeyException;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/shield/v1")
final class ShieldController {
    record Change(Rule rule, String reason) {}
    private final PolicyStore store;
    private final byte[] admin;
    private final SecureRandom random = new SecureRandom();

    private boolean investigate;
    private ServiceDirectory directory;
    void directory(ServiceDirectory directory) { this.directory=directory; }
    void investigate(boolean enabled) { investigate=enabled; }
    record AdminDecision(String decision, String reason) {}

    private final RuleWorkflow workflow;
    ShieldController(PolicyStore store, String token, RuleWorkflow workflow) {
        this.workflow=workflow;
        if (!token.matches("[!-~]{32,256}")) throw new IllegalArgumentException("Configure a random Shield admin token (32-256 chars)");
        this.store = store;
        this.admin = hash(token);
    }

    private static byte[] hash(String token) {
        try { return MessageDigest.getInstance("SHA-256").digest(token.getBytes(UTF_8)); }
        catch (GeneralSecurityException e) { throw new IllegalStateException(e); }
    }

    private static byte[] credential(String header) {
        if (!header.startsWith("Bearer ")) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
        return hash(header.substring(7));
    }

    private void authorize(String header) {
        if (!MessageDigest.isEqual(admin, credential(header))) throw new ResponseStatusException(HttpStatus.UNAUTHORIZED);
    }

    @PostMapping("/evaluate")
    Decision check(@RequestHeader(value="Authorization", defaultValue="") String auth, @RequestBody Context context) {
        return store.evaluate(store.service(HexFormat.of().formatHex(credential(auth))), context, true);
    }

    @PostMapping("/preview/{service}")
    Decision preview(@RequestHeader(value="Authorization", defaultValue="") String auth,
                     @PathVariable String service, @RequestBody Context context) {
        authorize(auth);
        return store.evaluate(service, context, false);
    }

    @PostMapping("/observations")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    void observe(@RequestHeader(value="Authorization", defaultValue="") String auth,@RequestBody Observation observation) {
        store.observe(store.service(HexFormat.of().formatHex(credential(auth))),observation,investigate);
    }

    @PostMapping("/sync")
    Snapshot sync(@RequestHeader(value="Authorization", defaultValue="") String auth,@RequestBody Registration registration) {
        return workflow.sync(store.service(HexFormat.of().formatHex(credential(auth))),registration);
    }

    @GetMapping("/capabilities/{service}")
    Map<String,String> capabilities(@RequestHeader(value="Authorization", defaultValue="") String auth,@PathVariable String service) {
        authorize(auth);
        return workflow.available(service);
    }

    @PostMapping("/drafts/groq")
    RuleWorkflow.Result generate(@RequestHeader(value="Authorization", defaultValue="") String auth,@RequestBody RuleWorkflow.Request request) {
        authorize(auth);
        return workflow.generate(request);
    }

    @PostMapping("/rules/{id}/drafts/groq")
    RuleWorkflow.Result revise(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                @PathVariable String id, @RequestBody RuleWorkflow.RevisionRequest request) {
        authorize(auth);
        return workflow.revise(id,request);
    }

    @PostMapping("/drafts")
    RuleWorkflow.Result stage(@RequestHeader(value="Authorization", defaultValue="") String auth,@RequestBody Change change) {
        authorize(auth);
        return workflow.stage(change.rule(),change.reason());
    }

    @GetMapping("/drafts")
    List<RuleWorkflow.Proposal> pending(@RequestHeader(value="Authorization", defaultValue="") String auth) {
        authorize(auth);
        return store.pending();
    }

    @DeleteMapping("/drafts/{id}")
    void reject(@RequestHeader(value="Authorization", defaultValue="") String auth,@PathVariable String id) {
        authorize(auth);
        store.discard(id);
    }

    @PostMapping("/drafts/{id}/approve")
    Rule approve(@RequestHeader(value="Authorization", defaultValue="") String auth,@PathVariable String id) {
        authorize(auth);
        return workflow.approve(id);
    }

    @ExceptionHandler(ResponseStatusException.class)
    ResponseEntity<?> failure(ResponseStatusException e) {
        return ResponseEntity.status(e.getStatusCode()).headers(e.getHeaders()).body(Map.of("detail",Objects.toString(e.getReason(),"Request denied")));
    }

    @GetMapping("/rules")
    List<Rule> rules(@RequestHeader(value="Authorization", defaultValue="") String auth) {
        authorize(auth);
        return store.current();
    }

    @GetMapping("/rules/{id}")
    List<PolicyStore.Revision> history(@RequestHeader(value="Authorization", defaultValue="") String auth, @PathVariable String id) {
        authorize(auth);
        return store.history(id);
    }

    @PostMapping("/rules")
    Rule publish(@RequestHeader(value="Authorization", defaultValue="") String auth, @RequestBody Change change) {
        authorize(auth);
        return workflow.baseline(change.rule(), change.reason());
    }

    @GetMapping("/events")
    List<PolicyStore.Event> events(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                   @RequestParam(defaultValue="0") int offset) {
        authorize(auth);
        return store.events(offset);
    }

    @GetMapping("/events/{id}/investigation")
    PolicyStore.Investigation investigation(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                             @PathVariable String id) {
        authorize(auth);
        return store.investigation(id);
    }

    @PostMapping("/events/{id}/investigation/retry")
    PolicyStore.Investigation retryInvestigation(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                                  @PathVariable String id) {
        authorize(auth);
        return store.retryInvestigation(id);
    }

    @PostMapping("/events/{id}/investigation/decision")
    PolicyStore.Investigation decideInvestigation(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                                    @PathVariable String id, @RequestBody AdminDecision decision) {
        authorize(auth);
        return store.decideInvestigation(id,decision.decision(),decision.reason());
    }

    @GetMapping("/events/{id}/messages")
    List<Object> export(@RequestHeader(value="Authorization", defaultValue="") String auth, @PathVariable String id) {
        authorize(auth);
        return store.export(id);
    }

    @GetMapping("/dashboard/overview")
    OverviewStatistics.Data overview(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                    @RequestParam(defaultValue="7d") String period,
                                    @RequestParam(defaultValue="UTC") String timeZone) {
        authorize(auth);
        return store.overview(period, timeZone);
    }

    @GetMapping("/dashboard/services")
    ServiceDirectory.Directory serviceDirectory(@RequestHeader(value="Authorization", defaultValue="") String auth) {
        authorize(auth);
        return directory.list();
    }

    @GetMapping("/dashboard/services/{service}")
    ServiceDirectory.Detail serviceDetail(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                           @PathVariable String service) {
        authorize(auth);
        return directory.detail(service);
    }

    @GetMapping("/applications")
    List<PolicyStore.Application> applications(@RequestHeader(value="Authorization", defaultValue="") String auth) {
        authorize(auth);
        return store.applications();
    }

    @PostMapping("/applications/{application}")
    Map<String,String> createApplication(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                         @PathVariable String application) {
        authorize(auth);
        String token=generateToken();
        store.registerApplication(application,HexFormat.of().formatHex(hash(token)));
        return Map.of("token",token);
    }

    @GetMapping("/applications/{application}/services")
    List<PolicyStore.ServiceKey> applicationServices(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                                      @PathVariable String application) {
        store.verifyApplication(application,HexFormat.of().formatHex(credential(auth)));
        return store.services(application);
    }

    @PostMapping("/applications/{application}/services/{name}")
    Map<String,String> registerApplicationService(@RequestHeader(value="Authorization", defaultValue="") String auth,
                                                   @PathVariable String application,@PathVariable String name) {
        store.verifyApplication(application,HexFormat.of().formatHex(credential(auth)));
        String token=generateToken();
        store.register(application,name,HexFormat.of().formatHex(hash(token)));
        return Map.of("token",token);
    }

    private String generateToken() {
        byte[] bytes=new byte[32];
        random.nextBytes(bytes);
        return HexFormat.of().formatHex(bytes);
    }

    @GetMapping("/services")
    List<PolicyStore.ServiceKey> services(@RequestHeader(value="Authorization", defaultValue="") String auth) {
        authorize(auth);
        return store.services();
    }

    @PostMapping("/services/{name}")
    Map<String,String> issue(@RequestHeader(value="Authorization", defaultValue="") String auth, @PathVariable String name) {
        authorize(auth);
        String token = generateToken();
        store.register(name, HexFormat.of().formatHex(hash(token)));
        return Map.of("token", token);
    }

    @DeleteMapping("/services/{name}")
    void revoke(@RequestHeader(value="Authorization", defaultValue="") String auth, @PathVariable String name) {
        authorize(auth);
        store.revoke(name);
    }

    @ExceptionHandler(DuplicateKeyException.class)
    @ResponseStatus(HttpStatus.CONFLICT)
    void conflict() {}
}
