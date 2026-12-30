# Spring Shield

The client runs inside each Spring MVC service. It downloads rules for that service, compiles CEL guards locally and checks requests before the controller runs. RabbitMQ announces rule updates. The client always retrieves the actual snapshot from the authenticated host. Groq drafts rules for administrators and stays outside the request path.

**Start with [Rule builder and local enforcement](RULE_ENGINE.md)** for plugin setup, the confidential download example, approvals and failure tests.

## Run on Windows

1. Open PowerShell in the repository. Use JDK 21 or a compatible newer JDK, Maven 3.9, Node 24 and npm. Check with `java -version`, `mvn -version` and `node -v`.
2. Enter `Set-Location .\shield` and run `.\build.ps1` on a fresh checkout. It installs the locked Angular packages, builds the console, runs the Java tests and installs both starters in the local Maven repository. Build Angular first on other systems too (`cd console && npm ci && npm run build`, then `mvn clean install` in shield). Maven alone can package a server without the UI.
3. Run `.\run.ps1` from this folder. Leave the terminal open. Unless SHIELD_ADMIN_TOKEN is already set, the script prints a fresh admin token for this run. Keep it private. Avoid terminal recording or sharing this screen.
4. When you see Started ShieldApplication, open [the console](http://127.0.0.1:8098/). Paste the token into **Admin token** and click **Sign in**. Reloading the browser signs you out. Stop the server with Ctrl+C.
5. **Rule library** shows 60 active policies on first start. Search for SUP-02. Edit the rule, type a reason and publish to create a new version. Pausing also creates a version. To undo an edit, copy the values from history into another version. A conflicting save returns HTTP 409. Refresh before trying again.
6. **Test a request** checks baseline rules only. It starts with a technician assignment. Click **Run check**. With the initial policy it allows OPEN. Change OPEN to RESOLVED and run again. SUP-02 blocks it. This preview does not create a log entry.
7. **Service keys** issues one key per service. Choose it-support-service and copy the key once into that service's secret configuration. Revocation stops new authenticated host calls. Clients discard local policy when the next sync is rejected.
8. **Decision log** shows central checks and asynchronously reported local blocks. Expand a row for the facts, decision ID and exact policy versions. **Export for Investigator** downloads the version 2 rule, case and alert messages in order. Review data before sharing.

## Connect a service

Add this dependency to its Maven dependencies after the local install.

```xml
<dependency>
  <groupId>io.github.najctl</groupId>
  <artifactId>shield-client-starter</artifactId>
  <version>1.0.0-SNAPSHOT</version>
</dependency>
```

Set these in the service's application.properties.

```properties
spring-shield.client.enabled=true
spring-shield.client.host=http://127.0.0.1:8098
spring-shield.client.token=${SHIELD_SERVICE_TOKEN}
spring-shield.client.timeout=2s
```

Provide a Spring bean implementing [ContextResolver](shield-client-starter/src/main/java/io/github/najctl/shield/client/ContextResolver.java). This is the business-specific part. [ClientServiceTest](shield-server/src/test/java/io/github/najctl/shield/integration/ClientServiceTest.java) shows the wiring with controlled test inputs. Replace those inputs with authenticated state and database lookups. Never copy identity, tenant, roles or booleans from an untrusted request. Recheck changing business conditions at write time in the service.

For Enterprise IT map PUT /api/support-tickets/{id}/assignment to support.assign-technician. Resolve the actor from authentication and the company from the ticket. Read status and technician eligibility from trusted records. The resolver builds a Context with these fields. This is also the payload for the legacy POST /shield/v1/evaluate endpoint.

```json
{
  "company": "novalume",
  "actor": "admin-1",
  "action": "support.assign-technician",
  "facts": {
    "identity_verified": true,
    "actor_active": true,
    "company_matches_actor": true,
    "record_in_company": true,
    "roles": ["company-admin"],
    "ticket_status": "OPEN",
    "technician_eligible_in_company": true
  }
}
```

The filter runs at order 0 on /* for inbound REQUEST dispatches reaching it. Authentication and any required identity filters must run earlier. A null context denies locally. Do not consume the request body in a filter without making it replayable. Resolve counted actions once per request. Calling check twice on a counted action increments twice. This servlet starter does not cover WebFlux, message consumers or internal Java calls automatically.

- A deny returns 403. A missing or expired snapshot, rejected sync credential or resolver error returns 503. A plugin error blocks the affected action with 403. Both stop the controller. The X-Shield-Incident header links evaluated requests to the log.
- Every matching enabled rule must pass and an exact enabled service/action rule must exist. A missing fact blocks. Review coverage before enabling the filter. Unmapped paths, including health endpoints, will be denied.
- The baseline operators are eq for typed equality, in for a scalar in a list, any for overlapping lists, and max for a nonnegative number at or below a limit. Values use JSON syntax.
- A star matches all services or actions. A pattern such as *.monitored matches an action ending in .monitored. The original examples include six suffix policies. These do not automatically apply to unrelated actions. To enforce CORE-09 for equipment.list, create an exact equipment-service rule for equipment.list using the max operator on requests_in_60s and supply an accurate counter from the service. For new limits use a local counter guard as described in RULE_ENGINE.md.
- The initial catalogue is a snapshot of agents/investigator/fixtures/rules.json with the example inputs removed. It includes CORE-09 versions 1 and 2. The host loads initial policies only when its policy table is empty. Validate these example-derived policies with business owners before use with real people.

## Host and data

The runnable shield-server bundles the console and shield-host-starter. To embed the API in a dedicated Boot application use the same Maven coordinates with artifactId shield-host-starter, a JDBC driver and datasource, spring-shield.host.enabled=true and spring-shield.host.admin-token from a secret. Use a random 32–256 character printable token without spaces. Keep host and client separate to avoid recursion.

The launch script stores H2 files under shield/data. Preserve them across restarts. The server includes a PostgreSQL driver for a separate deployment with SPRING_DATASOURCE_URL, SPRING_DATASOURCE_USERNAME and SPRING_DATASOURCE_PASSWORD. Test PostgreSQL separately. Start a single instance for initial schema creation. The local server binds to loopback. Use HTTPS for remote services, a request size limit at the proxy, protected database backups and a retention policy for stored facts. The current admin token is shared, so history records a reason and time without individual admin attribution. One host manages one policy catalogue across companies. Do not give a service key to a browser or end user.

## Optional AI handoff

The export uses application enterprise-it-shield to separate live revisions from sample records. It includes the company and observed facts. Only export non-sensitive data. For up to 64 matched rules, submit a downloaded file from agents/investigator with your existing RabbitMQ configuration and Python environment.

```powershell
.\.venv\Scripts\python.exe agent.py submit "C:\path\to\downloaded-file.json"
```

Use the existing orchestrator worker with --provider groq if you want model review. Match the export's application and company when looking up reports. This is an explicit handoff. The host never applies an AI suggestion automatically.
