# Publish and enforce a download limit

Spring Shield runs in two places. The **host** owns the catalogue and the approval screen. The **client** is the dependency inside the protected Spring MVC service. It uses trusted facts from that service. The client looks up a business action in a local map, adds matching global and suffix rules, and runs the compiled conditions. The service maps endpoints to actions in its ContextResolver. No raw URL is trusted as an action.

## Build and configure

Follow [the Windows build and first sign-in steps](README.md). Run the commands from the shield directory. Build the console before packaging the server. On a clean checkout, build.ps1 also installs the starter artifacts locally. To start with a permanent admin token, provide SHIELD_ADMIN_TOKEN through your secret manager. If the existing Windows launcher sets this value, keep using that launcher. The default run.ps1 generates a temporary one when unset.

Set GROQ_API_KEY in the host environment only if you want live drafts. Keep keys out of source files, admin prompts and logs. The host calls the Groq OpenAI-compatible chat completions endpoint using a strict JSON schema, temperature zero and a 30-second timeout. The default model is openai/gpt-oss-20b. Override spring-shield.host.groq-model only with a model that supports strict structured outputs. See [Groq structured outputs](https://console.groq.com/docs/structured-outputs). No OpenRouter, Ollama or automatic fallback is used here.

Choose **Service keys** and issue a key for document-service. Supply that key to the document application's environment as SHIELD_SERVICE_TOKEN. Follow [the client Maven instructions](README.md). Add these properties to the document service.

```properties
spring-shield.client.enabled=true
spring-shield.client.local=true
spring-shield.client.host=http://127.0.0.1:8098
spring-shield.client.token=${SHIELD_SERVICE_TOKEN}
spring-shield.client.timeout=2s
spring-shield.client.refresh=15s
spring-shield.client.max-age=60s
spring-shield.client.report-blocks=true
spring-shield.plugins.document=true
spring-shield.plugins.calendar=true
spring-shield.plugins.zone=Africa/Casablanca
spring-shield.plugins.open=09:00
spring-shield.plugins.close=17:00
spring-shield.plugins.redis=true
spring.data.redis.host=127.0.0.1
spring.data.redis.port=6379
spring.data.redis.connect-timeout=1s
spring.data.redis.timeout=1s
```

Use your actual business timezone. The calendar treats Saturday and Sunday as closed and supports one daytime interval. Use a custom plugin for holidays or overnight hours. Configure the same protected Redis database for all replicas of this service. Use separate environments and TLS outside local testing.

For push updates set the following on **both** host and client. Use your own RabbitMQ virtual host, credentials and TLS in a shared environment. The broker is optional for periodic sync.

```properties
spring-shield.rabbit.enabled=true
spring.rabbitmq.host=127.0.0.1
spring.rabbitmq.port=5672
spring.rabbitmq.username=${SHIELD_RABBIT_USER}
spring.rabbitmq.password=${SHIELD_RABBIT_PASSWORD}
```

The durable fanout exchange shield.policy.changed.v1 sends refresh hints to a separate anonymous queue for each connected client. A missed hint is recovered by periodic sync. The hint contains no policy, service secret or incident. Publication means committed to the host database. It does not prove every client has refreshed.

## Try the rule

1. The protected service needs a ContextResolver mapping its download endpoint to documents.download. Supply company, authenticated actor ID and trusted facts. In this example the caller has the auditor role. DOC-02 already denies the plain employee role. Do not change that permission to demonstrate the counter.
2. Read confidential from the document record. Supply boolean true for identity_verified, actor_active, company_matches_actor and record_in_company only when verified. Supply roles as an array containing auditor for this test. Never accept these values as client assertions. The test fixture in RuleLifecycleTest demonstrates the wiring without a real Enterprise IT database.
3. In the console choose **AI rule builder**, **document-service**, **documents.download**. Confirm the available plugins include confidential (bool), outside_hours (bool), request_count (int). Refresh after starting the service. Missing capabilities pause creation. Install the missing plugin, wait for sync and resubmit.
4. Enter “Outside working hours, block each user's confidential document downloads after 50 confidential attempts in the last ten minutes. Count confidential attempts at all hours.” Click **Draft with Groq**. This sends the description, business action and available capability names and types to Groq. A response never activates a rule by itself.
5. For a repeatable offline run select **Write the condition manually**, check all three inputs and use the values below. Choose **Validate and save draft**.
6. Check the action, threshold, window, count filter and effect in **Awaiting approval**. Use **Discard** for incorrect suggestions. Click **Approve and publish** only for a correct one. A draft and its approval can use the same admin account. There is no enforced two-person review.
7. After sync, try the service's download endpoint outside hours. With a fresh counter and an otherwise authorized actor, attempts 1–50 reach the controller. Attempt 51 returns HTTP 403. An ordinary document neither increments the count nor triggers this rule. Inside working hours the counter continues but the deny condition is false. The rule counts authorized attempts, including retries and blocked attempts, not completed file transfers.
8. Open **Decision log** for reported blocks. **Export for Investigator** remains an explicit administrator action. The Investigator, Reviewer and Judge do not generate, approve or enforce these policies.
9. In **Rule library** choose **Edit** on the published guard. Change the threshold, enter a reason, save a draft and approve again. The host preserves previous versions. Switching versions starts a new counter. Pausing also requires approval and does not remove baseline rules.

| Field | Value |
|---|---|
| Window in seconds | 600 |
| Count when | `confidential` |
| Block when | `confidential && outside_hours && request_count > 50` |

## How it works

- **Registration.** The client authenticates with its service key and sends its instance ID and typed plugin names to POST /shield/v1/sync. The server derives service identity from the key and returns only shared rules and that service's catalogue. A capability is available only when every instance seen in the last 90 seconds advertises the same type. Registration describes installed tools, not runtime health.
- **Draft.** The host accepts either POST /shield/v1/drafts/groq or a manual rule at POST /shield/v1/drafts. A missing requirement returns a missing list and no approvable draft. The AI can suggest an incorrect interpretation. Verify intent before approval. No generated Java or scripts run.
- **Validation.** [CEL Java](https://github.com/cel-expr/cel-java) compiles boolean expressions with declared variables and no standard macros. No plugin calls are exposed inside CEL. An expression must reference declared inputs. A counter requires a separate boolean count filter without request_count, a window of 1–86400 seconds and use of request_count in the deny expression. Other rules use 0 and an empty count filter. Baseline access rules still use the original editor.
- **Approval.** GET /shield/v1/drafts lists pending changes. POST /shield/v1/drafts/{id}/approve rechecks the version, target and registry. Deleting the draft and inserting the immutable next revision share a transaction. Stale edits conflict. DELETE /shield/v1/drafts/{id} discards one. Service credentials cannot approve. The direct baseline endpoint rejects CEL writes.
- **Enforcement.** The default Boot client precompiles changed snapshots before replacing its in-memory index. Exact and suffix matches avoid scanning every rule per request. Existing permissions run first. CEL can only add a block. A missing fact, invalid plugin output or Redis failure blocks the affected guard. The Redis script uses server time, an atomic sorted set and expiry per service, tenant, rule version and actor. At 100,000 entries in a window it fails closed. Estimate memory and throughput before production.
- **Outages.** Missing or expired snapshots return HTTP 503. Brief network failures retain the last valid snapshot for at most the configured max age. A rejected service token clears the snapshot on sync. Refresh must be 500 ms to 30 seconds and shorter than max age. The old central client mode (spring-shield.client.local=false) and the host preview cannot execute local plugins. They conservatively block actions with active CEL guards.
- **Audit.** Local blocks are sent asynchronously to POST /shield/v1/observations. The host verifies service, action and evaluated rule versions. The queue holds 256 pending observations. Delivery is best effort and may drop records under overload, shutdown or host outage. The stored facts come from the service context, not a full record of plugin state. Only include necessary non-secret facts. Disable reporting with spring-shield.client.report-blocks=false if required.

## Extend the service

Implement [Plugin](shield-engine/src/main/java/io/github/najctl/shield/engine/Plugin.java) as a trusted Spring bean. Return a unique lowercase name, type bool, int or string, and a Boolean, Long or String respectively. Keep reads bounded and side-effect free, apart from the dedicated request_count counter. Review and install the implementation in each service replica. Names are part of the rule contract. Do not change their meaning silently. The host never installs uploaded code. See [the built-in implementations](shield-client-starter/src/main/java/io/github/najctl/shield/client/ProtectionPlugins.java).

## Reproduce verification

Run from shield after building Angular. The ordinary suite uses an isolated HTTP substitute for Groq and temporary H2 databases. It skips two infrastructure tests unless configured. Use dedicated disposable local Redis and RabbitMQ instances with loopback access and the broker's local default test account. Do not target production. Set both ports to match the instances available on your machine.

```powershell
$env:SHIELD_TEST_REDIS_PORT = "6379"
$env:SHIELD_TEST_RABBIT_PORT = "5672"
mvn -B -ntp clean verify
```

[RuleLifecycleTest](shield-server/src/test/java/io/github/najctl/shield/host/RuleLifecycleTest.java) starts a host and a separate protected servlet service. Its broker test uses a 30-second polling interval and expects a refresh within eight seconds. It shuts down the host before exercising the 51-request boundary. LocalPoliciesTest covers time boundaries, missing facts, expired snapshots, Redis expiry and tenant separation. Check the test summary for skipped infrastructure checks.

This repository does not modify the separate Enterprise IT applications. Each service owner must supply trusted fact resolution, deploy the starter and configure infrastructure. Validate specific model outputs, business permissions, backup/restore, secret rotation, production Redis sizing, audit retention and broker recovery before deployment.
