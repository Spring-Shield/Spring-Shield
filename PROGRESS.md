# Spring Shield progress

## Plan

1. Reuse the running Enterprise IT and agent infrastructure. Verify both logins and preserve the existing Enterprise IT worktree changes.
2. Wire the Shield client into the document service first. Resolve identity from a verified login and document scope from PostgreSQL. Verify registration and live versioned Redis enforcement.
3. Persist a violation before publishing it to RabbitMQ. Reuse the existing Investigator and Reviewer, respect Groq Retry-After, and show the report and human decision in the dashboard.
4. Apply verified protection to the remaining services, finish employee account provisioning, and provide a Windows startup command and browser walkthrough.

## Checkpoint

- Read HANDOFF.md, the current Shield and agent guides, and inspected the repository and Enterprise IT service structure. The Enterprise IT checkout has existing changes to employee, gateway and frontend files. Preserve those changes.
- Docker verification found the Enterprise IT stack running with 25 containers and the Investigator broker plus Redis running.
- The previous run verified Redis and RabbitMQ against the Shield test service and one RabbitMQ/Groq fixture. A real Enterprise IT violation and dashboard report remain unverified.
- The 13-case evaluation is paused by request. The LLM Judge stays outside this work.

## Implementation checkpoint

- Added document request context resolution from validated Keycloak claims, an active employee lookup and a tenant-scoped PostgreSQL document lookup. Added bounded upload replay so the controller still receives its validated request.
- Added transactionally stored case jobs, RabbitMQ publishing with confirmations, correlated report persistence, and dashboard controls for a human decision. Added per-message Groq Retry-After delivery delays.
- Added the local launcher with HTTPS, an isolated case broker, Redis, project credentials, and builds for the projects. The first corrected startup completed with all configured services healthy.
- Verified real HTTP 200 on the Shield dashboard/API using the generated token and on Enterprise IT /session using the existing Alpha auditor. This PC's persisted Keycloak realm has the earlier Alpha accounts even though the current fixture files name Novalume accounts.
- The first download verification returned HTTP 401 from the document service. The gateway was stripping credentials before the service saw them. Built a dedicated verified-token filter and am redeploying it now.
- Added Keycloak provisioning from the company admin's employee creation form and compiled the service and frontend. Creating a new account and logging in with it are still unverified.
- Still to verify: the Reviewer report and administrator report decision in the dashboard; the end-to-end checks for the other services.

## Live results on the PC

- `./start-spring-shield.ps1 -SkipBuild -LocalSampleData` started the integrated stack from immutable artifacts. The project Docker services reached healthy status.
- Chrome signed in to both applications. The Enterprise IT employee form returned `POST /api/employees HTTP 201`; Chrome then signed in as that new employee and `/session` returned HTTP 200 with the Finance role.
- The document download returned HTTP 200 with `X-Shield-Incident`. Shield showed a connected `document-service` instance with `request_count=int`.
- The live Groq draft returned `request_count > 12`, `windowSeconds=1`, `countWhen=true`. Shield approved `CEL-1435d75a-8664-4ab5-9f9b-ceee6b02e276` version 1. Real download results were twelve HTTP 200 responses and one HTTP 403.
- Incident `04548f7d-f421-4643-9e6e-98559159cf91` was published through RabbitMQ. The worker stored the exact rule versions and case and started the Investigator. Groq returned HTTP 429 with Retry-After 864 seconds at 17:54:14 UTC. The pending retry was scheduled for roughly 18:08:38 UTC. The dashboard API reported `submitted`. Continue waiting on this one incident with `verify-enterprise-shield.py --incident 04548f7d-f421-4643-9e6e-98559159cf91`. Do not create another violation to recover the report.
- Version 3 was drafted with real Groq from rule version 2 and lowered the same policy back to 12. The protected service applied it without restarting. All 12 downloads returned HTTP 200 and Redis counted all 12 in 233 ms.
- Version 2 raised the same rule to 13. The document container start time remained `2026-12-31T17:50:47.904319046Z`. All 13 downloads returned HTTP 200. A dedicated Redis monitor proved those 13 counter increments spanned 327 ms despite slower HTTP response completion. The stored block retains rule version 1.
- Found that Maven reused a packaged document JAR after only a dependency changed. The launcher now forces JAR creation and validates content-addressed deployment copies. This prevents an older Shield client from being silently reused.
- Rotated the local TLS keystore password after the initial Java trust-store startup logged it. The certificate and application credentials were preserved.
- Final document regression: a list request and 12 download requests all returned HTTP 200. Redis recorded exactly 12 version 3 increments over 182 ms. The document list therefore did not consume download quota. The Java revocation test verified that bootstrap cannot restore a revoked token. The Java suite passed 13 tests with zero skips, and the targeted Python suite passed 26 tests.
- The final case and admin rejection survived host restarts and the database migration. The PC stack runs 28 project containers, plus the existing separate Investigator broker.
- No 13-case agent evaluation was started.

## Groq retry recovery

- RabbitMQ delivered the first retry at 18:09:53 UTC. Groq returned another HTTP 429 with Retry-After 864 seconds. During a manual broker check I accidentally released this newer attempt before its own deadline. Groq returned 429 again at 18:10:27 UTC. The original incident stayed intact and attempt 3 was deferred until approximately 18:24:51 UTC.
- Added an absolute UTC deadline to retry headers. The worker enforces it even when an operator moves an alert early. A real RabbitMQ private-queue probe confirmed the message returned at or after its deadline with its attempt unchanged. The targeted Python suite passed 26 tests.
- The original alert returned to the worker after the cooldown at 18:25:40 UTC. Real Groq `openai/gpt-oss-120b` ran the Investigator and Reviewer for incident `04548f7d-f421-4643-9e6e-98559159cf91`. The dashboard reported `reviewed`, with both agents returning `needs_evidence` and zero corrections. Chrome displayed both outputs. A test administrator rejection persisted after reloading the report. No new violation or 13-case evaluation was used for the retry.

## Next Enterprise IT coverage

- Enterprise IT commit `406b7d0` contains document enforcement and employee account enrollment. Existing local changes in that checkout are separate.
- Next candidate is `it-support-service`. The current catalogue covers assignment and repair, but not ticket creation, the company queue, or the personal and assigned queues. Those routes need approved baseline rules before enabling a fail-closed filter across the service.
- Assignment needs the caller's validated company and active employee state, the ticket's current status from its tenant-scoped PostgreSQL row, and technician eligibility from the company directory. Repair also needs the assigned technician from the same database row and a check that the payload technician matches the caller. The existing service locks and revalidates the ticket before writing, so Shield's read must not replace that final check.
- For services with internal HTTP callers or asynchronous message consumers, inventory those callers and preserve their authorization paths before enabling a blanket request filter.

## IT Support and application registration

- Added an application credential for `enterprise-it-shield` and application-scoped service registration. Live checks listed `document-service` and `it-support-service` for that credential and returned HTTP 401 for another application's roster and rule administration.
- Ran `./start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b` and `./agents/investigator/.venv/Scripts/python.exe -B verify-enterprise-services.py support`. The gateway was healthy. The company-admin and technician logins returned HTTP 200. Shield evaluated all six support routes. Ticket creation returned 201, queue reads returned 200, assignment and repair returned 204, and assigning the resolved ticket returned a Shield 403.
- IT Support verifies the Keycloak identity and reads active employee and technician records from the directory and ticket state from tenant-scoped PostgreSQL. The service still locks and checks the ticket before updating it.
- Re-read the stored case `04548f7d-f421-4643-9e6e-98559159cf91`. It recorded the decisive CEL rule and version and the block, but omitted the actual Redis counter value. The Investigator explicitly requested this count. The Reviewer model returned approval, and the Reviewer's validation converted that to `needs_evidence` because the proposal itself needed more evidence. The stored review has `source=validation` and `error_code=needs_evidence`. The original case, report, and administrator decision were left intact.
- Remaining services need individual resolver and live checks. For services with internal callers, first confirm which routes and authenticated identities must continue to work. The 13-case evaluation remains paused.

## Equipment

- Enabled Shield on all six Equipment routes using signed Keycloak claims, tenant-scoped PostgreSQL asset state, and the company directory for the assignment recipient. Retained the service's transactional asset checks.
- Ran `mvn -Dmaven.repo.local=C:\Users\HP\.m2\repository -B -ntp -Dmaven.jar.forceCreation=true -f shield/pom.xml -pl shield-server -am install`. Build succeeded. The Shield reactor had 11 passing tests and 2 skips. The shared integration module, config server and Equipment service also built successfully.
- Launched `./start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b`. The gateway, Shield and Equipment were healthy. The application registry listed three connected services: document-service, equipment-service and it-support-service.
- The live `verify-enterprise-services.py equipment` check exited 0. Shield evaluated company list 200, create 201, assign 204, personal list 200, return 204, and history 200. History showed ASSIGNED and RETURNED for the same employee. A second return was blocked with HTTP 403 and a Shield incident header.

## Software Access

- Shield resolved the signed caller, tenant, request owner, reviewer, status and access state using Keycloak, the employee directory and PostgreSQL. The standard client configuration now uses the existing Shield Redis instance.
- The Shield, integration, config-server and Software Access modules packaged with the existing Maven cache. The first Docker startup timed out while Software Access and Equipment were starting. Both subsequently returned HTTP 200 on their health checks. The same launcher run with `-SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b` brought the gateway up and reported the Investigator worker connected.
- `verify-enterprise-services.py software` exited 0. The application registry listed Software Access, Equipment, IT Support and Documents. The company list and personal list returned 200, request creation returned 201, and Shield blocked a grant before approval with 403. The subsequent approval, grant and revocation each returned 204. The final person-scoped read showed APPROVED and REVOKED.

## Finance

- Shield checks the authenticated Finance caller and tenant, reads invoice status and totals from PostgreSQL, and verifies the real purchase order and delivered state through the existing service clients. Existing locked invoice transitions still revalidate before updating.
- Maven used `-Dmaven.repo.local=C:\Users\HP\.m2\repository` and exited 0 for Shield, the integration module, config server and Finance. The launcher made the stack healthy and the application roster showed five connected services.
- `verify-enterprise-services.py finance` exited 0. Invoice list and PDF returned 200, invoice creation returned 201, an amount mismatch received a Shield 403, and the valid approval and payment each returned 204. The PDF began with `%PDF-`, and the reloaded invoice was recorded as PAID.
- `verify-enterprise-shield.py --incident 04548f7d-f421-4643-9e6e-98559159cf91 --timeout 30` returned dashboard HTTP 200 and status `reviewed`. The original agent statuses and the administrator rejection are still present.

## Notification

- The resolver verifies the Keycloak caller, checks the recipient in the company directory on send, and reads recipient and unread state from tenant-scoped PostgreSQL on mark-read. The existing RabbitMQ consumer is outside this HTTP filter.
- Maven packaged with the existing `C:\Users\HP\.m2\repository` cache. The notification container, RabbitMQ, and gateway reached healthy status, and `verify-enterprise-services.py notification` listed six connected services under the Enterprise IT application.
- The live probe exited 0. Notification creation returned 201, the recipient's inbox returned 200, and marking it read returned 204. The next inbox read showed READ for the same item. Shield returned 403 when the recipient attempted to mark it read again.

## Supplier

- Shield checks the signed caller, supplier and order company, supplier match, delivered state, remaining quantity and duplicate receipt reference. The existing delivery transaction still checks these business constraints when it writes.
- Finance now validates delivered state through a private per-order Boolean lookup. The lookup uses the caller's existing signed Keycloak token. Supplier resolves the actual purchase order and validates tenant and role before returning the state. No new machine header is used.
- The Shield, integration, config-server, Supplier and Finance builds all exited 0 using the requested Maven cache. Supplier, Finance and the gateway were healthy. The application roster showed seven connected services.
- `verify-enterprise-services.py supplier` returned 201 for supplier creation and the shipped delivery, 200 for supplier list, order list and delivery list, and a Shield 403 for an oversized receipt. The same invoice returned 403 before delivery and 204 after a valid receipt returned 201. A subsequent protected Finance list returned 200 and confirmed invoice `11af66d9-2da6-4609-8b44-67e96fa160ef` was stored as APPROVED.

## Purchasing

- The resolver verifies Keycloak identity and active company membership, reads the purchase request owner and status from PostgreSQL, and checks for an existing order or price before enforcement.
- Shield, integration, config-server and Purchasing packaged successfully with the requested Maven cache. The first launcher run reached its 12-minute deadline before the gateway was ready. The launcher now waits up to 20 minutes. The retry reused the same artifacts and reached healthy status.
- `verify-enterprise-services.py purchasing` exited 0. It checked the request and order routes, including a Shield 403 for creating an order before approval and another 403 for changing an already priced order. Request creation and eligible order creation both returned 201, and the decision returned 204.
- Authenticated Finance and Supplier calls fetched the protected order, invoice creation returned 201, and the real decision notification arrived through RabbitMQ in the requester's protected inbox. The application registry listed eight connected services.

## Audit

- Audit reads verify the Keycloak caller and active company membership. The existing audit ingestion credential authenticates the gateway before Shield evaluates the write, and the controller still checks that same credential. Shield verifies the audited employee is in the event's company. The launcher provisions a random ingestion credential only when no credential is configured.
- Shield, integration, config-server and Audit built successfully with the requested Maven cache. All 28 project containers were running and nine services were connected under the Enterprise IT application.
- A direct request without the Audit ingestion credential returned HTTP 403. `verify-enterprise-services.py audit` exited 0. Company-admin and auditor logins returned 200. A protected equipment mutation returned 201, and the auditor found the resulting gateway audit event with the correct employee in the protected audit list (200).
- The live Shield dashboard still returned HTTP 200 for case `04548f7d-f421-4643-9e6e-98559159cf91` and retained the reviewed status and administrator rejection. The 13-case agent evaluation remains paused.

## Company/Employee pending

- Scoped Keycloak service accounts for the directory callers are approved. The current realm configuration and running container exposed no client-administrator credential. The existing offboarding account has only the realm roles `manage-users` and `query-users`. Client creation awaits access to an existing client administrator.
- `prepare-directory-accounts.ps1` is pending with Company/Employee. Its plan runs locally. The private import was prepared and checked for ten confidential client definitions, each with the directory audience, caller-specific read permissions and a 120-second token lifetime. The import is Git-ignored and has not been submitted to Keycloak.
- Once the accounts can issue the expected tokens, enforce their signed directory read permissions in Company/Employee and verify the gateway's activity checks, employee login and CRUD, and both synchronous and RabbitMQ-backed callers. Keep the current directory deployment active until the authenticated callers are ready.

## Structured Redis case evidence

- Saved the measured Redis count and window on each applicable CEL evaluation. The host ties the measurement to the exact published rule version and exports it as the citable `request-count` evidence. A skipped or unavailable counter supplies no measurement. Historical cases still load without the new field.
- Ran the Shield Java reactor with `-Dmaven.repo.local=C:\Users\HP\.m2\repository`. Eleven tests passed. Two tests gated on independent local Redis and RabbitMQ test ports skipped. The document service packaged and deployed successfully.
- Ran `verify-enterprise-shield.py --username alpha-auditor --violate-version CEL-1435d75a-8664-4ab5-9f9b-ceee6b02e276 --limit 12 --redis-container enterprise-it-platform-shield-redis-1 --timeout 3600`. The existing version 3 rule produced twelve HTTP 200 responses and one HTTP 403. Redis recorded thirteen increments in 786 ms. Case `ee05f2a9-5645-40e6-9ae9-9a1939239bc3` stored a count of 13 for the one-second window and the decisive version 3 rule.
- Groq Investigator `openai/gpt-oss-120b` returned `no_change`. The Reviewer returned `approved` from the model with zero corrections. Both cited `request-count`. The report is ready for a human decision. The original case remains reviewed with its prior administrator rejection.

## Company/Employee rollout check

- Checked the project environment and Compose configuration for Keycloak administrator credentials. Only the administrator service URL was configured. The existing realm's offboarding account cannot create clients.
- Wired the opt-in Company/Employee resolver and strict directory-read authorization, signed workload tokens for all ten callers, and guarded startup through `-ProtectDirectory`. Maven packaged Company/Employee, the gateway, the shared integration, Shield and all directory callers. The Compose profile and PowerShell syntax passed static validation.
- Ran `./start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b -ProtectDirectory`. Artifact checks passed. Keycloak returned HTTP 401 for `shield-directory-api-gateway`, so the launcher stopped before enabling directory protection. The existing Company/Employee and gateway containers were both running and healthy.
- Apply the private `shield/data/directory/accounts-import.json` through the `enterprise-it` realm's Partial import dialog with conflict handling set to Skip, then repeat the same launch and run `verify-enterprise-services.py company`. The Company/Employee changes remain uncommitted until verified live. No Keycloak users or clients were overwritten or deleted.

## Company/Employee rollout verified live

- Applied the private Keycloak manifest to `enterprise-it` with Skip. The receipt reported 10 added, 0 skipped and 0 overwritten. Initialized the backing service-account users for those 10 new clients through Keycloak's service-account endpoint. The startup verifier checked the issuer, caller, audience, read scopes and lifetime of all ten live workload tokens.
- Revoked admin roles from both temporary master-realm service accounts. The first account was also disabled and both its old token and a fresh grant returned HTTP 401. The second temporary account's next admin request returned HTTP 403 after its role was revoked. The accounts and their stopped maintenance containers were retained to preserve existing resources.
- Ran `./start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b -ProtectDirectory -PreserveContainers`. The launcher started 12 application containers and retained their originals. Verified presence of all 28 original project containers and 14 original project volumes. All ten backends and the gateway passed health checks, and the worker connected. The dashboard returned HTTP 200 for the existing reviewed Redis case.
- Ran `./agents/investigator/.venv/Scripts/python.exe -B verify-enterprise-services.py company`. Exit code 0. The application roster included all 10 services. Company admin login returned HTTP 200. Shield-protected company profile, department, technician, employee and support-ticket reads returned HTTP 200. Employee creation returned HTTP 201. The new employee logged in with HTTP 200 and read their own company profile through Shield with HTTP 200. The admin update returned HTTP 204, and a follow-up HTTP 200 confirmed the saved change for employee `f2adf836-cc68-4da0-aa3c-a0be1785ffc5`.
- Left the verification employee in place. The 13-case evaluation remains paused.

## Full browser workflow

- Ran the local browser workflow in Chrome via Playwright. The test profile used a loopback connection that verified Shield's upstream TLS with `shield/data/tls/localhost.pem`. Created one Auditor through Enterprise IT (HTTP 201), then signed in through Keycloak and verified the same employee `e6d5d2e6-1e27-4344-9311-0110ea8d0134` could open Documents (HTTP 200).
- Used the Shield AI rule builder to draft with Groq and publish `CEL-92c4fc65-c492-4c7e-9c9d-ca7aa06037b4` version 1 (two document downloads per employee per minute). Used Preview revision with Groq to publish version 2 (one per minute). Both Groq draft requests returned HTTP 200.
- Found the live Decision log returned HTTP 500 when reading historical events whose evaluations lacked `request_count_evidence`. The fix defaults only that field on stored event reads. The existing HTTP integration test now reads and exports an older H2 record. Ran `mvn -Dmaven.repo.local=C:\Users\HP\.m2\repository -B -ntp -f shield/pom.xml -pl shield-server -am -Dmaven.jar.forceCreation=true package`. Build succeeded with 11 passing tests and 2 skipped broker/Redis integration tests.
- Deployed with `./start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b -ProtectDirectory -PreserveContainers`. Verified that 40 original project containers remain present and that Chrome reopened the Decision log with HTTP 200.
- In Chrome, the first download of `meeting-room-camera-setup.txt` completed. The second produced one Shield case, `797a5290-431c-40d2-b4f7-267d8c545950`, under rule version 2. Both the recorded evidence and a direct Redis ZCARD read showed two requests in the 60-second window. The Groq Investigator returned `no_change`, and the model Reviewer returned `approved` with zero corrections. The browser recorded `adminDecision=approved` with HTTP 200. Approving the report left the rule at version 2.
- Paused the test rule separately as version 3, retaining the employee, incident, report, and rule history. Kept the 13-case evaluation paused.

## Beginner browser check

- Keycloak logged `user_not_found` for the recent failed submissions. The usernames recorded on those failures differed from `alpha-admin`. The password in the existing demo guide matched the local fixture documentation. A fresh Chrome session returned HTTP 200 from `/session` for `alpha-admin` with the `company-admin` role. No password reset was needed.
- Verified employee creation through the UI (HTTP 201), sign-in as the new Auditor, and the Documents screen (HTTP 200). Drafted with Groq and published one download per user per 60 seconds. The first download completed and the second produced case `a9696a1c-d1fa-446f-bde6-ddcc164296f5` with a recorded Redis count of two.
- RabbitMQ had queued work and no Investigator consumer. Resumed the existing Groq worker. The Investigator returned `no_change` and the independent model Reviewer returned `approved` with zero corrections. Verified the report in the browser, then paused the test rule as version 2. The case remains available for human review.
## Docker worker and investigation recovery

The first cold start of the retained stack exposed a startup ordering problem. Discovery exited when it reached Config Server before it was ready. Starting every JVM simultaneously also caused the case broker's five second health check to time out even though RabbitMQ was accepting connections. The launcher now waits for existing infrastructure, starts protected apps in batches, and runs the Groq worker under Docker with a RabbitMQ heartbeat and restart policy. It reuses matching services and retains older generations on updates.

The former Windows worker was absent when work stayed queued. Historical logs also showed 20 automatic HTTP 429 retries and four exhausted 429 cases in one run. The console now polls the saved case, distinguishes broker, worker and provider delays, expires overdue work, and lets the admin retry the same saved case. Both automatic retries and the administrator retry honor the provider's deadline.

- Launcher: `pwsh -NoProfile -File .\start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b -ProtectDirectory -PreserveContainers`. Output: `Started 13 updated containers and retained all 12 originals`. Worker healthy with zero restarts and `worker_connected` for `shield.investigator.v2`.
- Chrome and Playwright: Shield login succeeded, Enterprise IT Keycloak login succeeded, employee creation returned HTTP 201, and the employee signed in as Auditor. The first document download completed. The second produced one block under rule `CEL-c14baa90-9a6e-470d-bffc-b36d76b02c9a` v1 with measured Redis count 2 within 60 seconds.
- Case `f92c4493-c909-4f37-9877-261235d455fc`: Groq returned HTTP 429 during review. RabbitMQ scheduled 16 seconds. The browser showed `working → waiting_retry → working → reviewed`. Investigator returned `no_change`, the independent model Reviewer returned `approved`, the report cited request count, and corrections were 0.
- Java reactor build succeeded with 11 passed and two skipped. Targeted agent unit tests passed 43. Those unit tests do not replace the real case above. The 13-case evaluation remains paused.
## Enterprise IT and Shield browser redesign

The user chose distinct light workspaces. Enterprise IT uses a violet workspace theme for navigation, tables and employee forms. Shield uses a teal operations theme with a blocked-request filter, evidence disclosure, separate Investigator and Reviewer sections, and a dedicated administrator decision area. These commits change frontend presentation only. Impeccable's detector returned an empty result for the changed UI files.

- Both Angular builds and the Maven gateway and Shield packages succeeded. The preserving launcher deployed the new frontends and retained their prior containers.
- Live Chrome with Playwright at 1440px and 390px verified both logins, Enterprise IT employee creation (HTTP 201), employee sign-in, the mobile menus, and no horizontal page overflow on the tested screens. Employee `33a5d653-dee3-4e2d-8d49-faae6eccb90d` was retained.
- Shield revised rule `CEL-c14baa90-9a6e-470d-bffc-b36d76b02c9a` to v3, `request_count >= 2` within 60 seconds. Chrome downloaded the first document and recorded one HTTP block for the second with Redis count 2. Case `eba753a5-09a7-4e87-8388-3ff698e2bc64` showed the exhausted Groq 429 state and the provider's cooldown. After cooldown, the browser retry returned HTTP 200 and queued the same case. The resumed investigation returned `no_change`, the independent Groq Reviewer returned `approved` with one correction, and the browser administrator approval returned HTTP 200. The temporary rule was paused as v4.
- Chrome also approved the original reviewed case `f92c4493-c909-4f37-9877-261235d455fc` and verified the decision persisted after dashboard redeployment and reload.
- Running stack: 29 project containers. Docker reported 27 healthy and zero unhealthy. Shield and Redis have no Docker health check and answered HTTP 200 and `PONG` respectively. Gateway and Keycloak answered HTTP 200, RabbitMQ returned `Ping succeeded`, and Eureka reported all ten Enterprise IT services `UP`.
- The 13-case evaluation remains paused. No fresh installation, alternate browser engines, invalid Groq key, or prolonged RabbitMQ outage was tested in this run.

## Incident report pilot for administrator approval

The incident opens in a dedicated view from the existing Decision log. The five sections show the recorded activity, the blocking rule and measurements, the AI recommendation, the independent review, and the human decision. The existing read endpoints provide the exact saved rule snapshots. Original identifiers, rule definitions, request evidence and AI wording remain in Technical details. When no account name was recorded, the main view shows its recorded role when available. No authentication, rule enforcement, or existing test rule was changed.

Chrome and Playwright checked a real rate-limit incident with 13 attempts in 1 second and a limit of 12, a purchase pricing incident without a request count, and a previously approved report. Verified desktop and phone layouts, both buttons requiring a reason, and Back restoring focus. No decision or retry was submitted. The agent writing prompts ask for short plain language while keeping the same evidence schema, checks, and verdict logic. Forty existing agent tests passed. The screenshot uses stored Groq reports.

Wait for the user's approval of this screenshot before redesigning the Overview, Services, Rules, or Incidents list. Leave the 13-case evaluation paused.

## Services dashboard verified

- Grouped existing registrations by application. Status and last-seen times come from Shield heartbeats. A recent Docker exit observation distinguishes a recorded crash from a normal stop. The detail shows applicable rules, recent recorded blocks and an Add rule link with that service selected.
- Started the preserved stack with `pwsh -NoProfile -File .\start-spring-shield.ps1 -SkipBuild -LocalSampleData -GroqModel openai/gpt-oss-120b -ProtectDirectory -PreserveContainers`. Exit 0. The startup verified all 10 directory workload tokens.
- The existing Maven build passed the new ServiceDirectory test. In Playwright with Chrome at 1440 and 390 pixels, verified 10 registrations, Documents rules and saved report, and Add rule targeting Documents. Stopped the existing Suppliers container, saw Disconnected and its retained last seen time with reconnect guidance, restarted it and observed a fresh heartbeat and Connected. The browser script reported PASS services-cycle. Crash display was covered in Java without deliberately crashing a live service.
- Existing data and retained containers were preserved. The 13-case evaluation remains paused.

## Overview dashboard verified

- Added an administrator-only read endpoint and a dashboard with calendar-day and week-to-date blocks, a filtered timeline, blocks ranked by service and decisive rule, and the recorded accounts or IPs with the most blocks. The total volume of requests is unavailable because local allows are not recorded. The filtered event count includes only saved decisions.
- Built the console and packaged the Maven reactor using the configured local repository. Twelve Java tests passed and two gated tests were skipped. The final frontend alignment was packaged without rerunning the Java tests because it did not change Java sources. Impeccable reported no findings in the changed Overview UI files.
- Deployed through the preserving launcher. Playwright compared the filtered values and service/rule rankings to the live saved decision history. HTTP 200 returned 9 blocks in 24 hours, 19 in 7 days and 19 in 30 days. The independent day/week counters were 0 and 19. Unauthenticated access returned 401, and bad time ranges and zones returned 400.
- Chrome checked desktop and 390px layouts, chart zero buckets, and identifier disclosure. Final captures were taken. The 13-case evaluation remains paused.
