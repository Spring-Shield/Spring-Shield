# Spring Shield RASP

Spring Shield protects the Enterprise IT services at runtime. Use the Shield console to manage versioned rules and review incidents investigated through RabbitMQ and Groq.

## Install on Windows

1. Start Docker Desktop in Linux-container mode. Install PowerShell 7, a JDK that can target Java 21 and includes `keytool`, Maven, and Node.js with npm. This PC uses Maven 3.9 and Node 24. Docker supplies Python for the worker.
2. If you received the combined ZIP, extract it and keep both projects in place. For a GitHub checkout, put [the Enterprise IT branch](https://github.com/spring-shield-team/enterprise-it-platform/tree/codex/enterprise-it-mvp) at `enterprise-it-platform/` inside the Spring Shield checkout. See [the Windows handoff guide](INSTALLATION-AMI.md) for the two clone commands and first start.
3. Keep your existing `agents/investigator/.env`. For a new checkout, set `GROQ_API_KEY` in that file. The launcher builds both frontends and the Java services, builds and starts the Docker worker, and generates `shield/.env`.

## Start

Run from the Spring Shield root in PowerShell 7.

```powershell
.\start-spring-shield.ps1 -LocalSampleData -ProtectDirectory -GroqModel openai/gpt-oss-120b
```

`-LocalSampleData` loads the local walkthrough fixtures. `-ProtectDirectory` enables Company/Employee protection and prepares a private Keycloak startup file with the base `enterprise-it` realm and all ten directory service accounts. When Keycloak starts on empty storage, it imports that file automatically. The launcher checks the ten tokens before starting the protected applications. The initial install requires no Admin Console import. Keycloak skips startup import when the realm already exists. [Keycloak startup import documentation](https://www.keycloak.org/server/importExport)

Wait for the launcher to print the Enterprise IT and Shield URLs. The first build and container startup can take several minutes. Maven defaults to `$env:USERPROFILE\.m2\repository`. Use `-MavenRepository` to override that path.

On an existing protected deployment with its backing services running, repeat the same command. Add `-SkipBuild` to reuse built JARs and `-PreserveContainers` to retain existing application containers during a replacement rollout. The launcher reuses an existing preservation record on later runs. Keep `shield/.env` and the ignored `shield/data/directory/` files with the Keycloak volume so the service credentials stay in sync. An older realm without the directory accounts needs the existing deployment migration before token verification can pass.

| Open | URL | Sign-in or use |
| --- | --- | --- |
| Enterprise IT | [http://localhost:8080/](http://localhost:8080/) | **Sign in with Keycloak**. With sample data, use `leila.amrani` and the password in the [Enterprise IT demo guide](enterprise-it-platform/DEMO_GUIDE.md). |
| Shield console | [https://localhost:8098/](https://localhost:8098/) | Paste `SHIELD_ADMIN_TOKEN` from `shield/.env`. For local HTTPS, configure browser trust using the project certificate at `shield/data/tls/localhost.pem`. |
| Keycloak | [http://localhost:8180/](http://localhost:8180/) | Enterprise IT realm and sign-in. |
| Service discovery | [http://localhost:8761/](http://localhost:8761/) | Check Eureka service registration. |

Use **Service keys** in the Shield console to check connected services. The launcher configures the application token `SHIELD_APPLICATION_TOKEN` and the service tokens `SHIELD_*_TOKEN` from `shield/.env`. Keep those values on the server. Worker logs are under `agents/investigator/runtime/`. Use `-RestartWorker` with the start command to reload its configuration.

## Check the investigation worker

Run `docker ps --filter name=investigator-worker` to find the active worker. Use `docker logs --tail 100 <worker-name>` to inspect its connection, provider responses and case IDs. The launcher waits for the worker to connect to the case broker. Docker restarts the worker after an unexpected exit.

The decision log refreshes an open investigation automatically. If Groq returns HTTP 429, Shield displays the scheduled retry time. A case that cannot finish shows an error and a **Retry investigation** button. That button queues the saved case again.

## Browser walkthrough for your first test

1. **Sign in as the sample company admin.** Open [Enterprise IT](http://localhost:8080/) and click **Sign in with Keycloak**. The sign-in form opens on `http://localhost:8180`. In **Username or email**, type `leila.amrani`. In **Password**, enter the shared demo password near the top of [the Enterprise IT demo guide](enterprise-it-platform/DEMO_GUIDE.md). Replace any autofilled text in both fields. Click **Sign In**. You should return to Enterprise IT and see **Company & employees**. An unrecognized username can show the same sign-in error as a wrong password.

2. **Create an employee.** At [Enterprise IT](http://localhost:8080/), click **Company & employees → Add an employee with a login**. Fill in **Full name**, **Job title**, a unique **Sign-in name**, and **Email**. Choose an **Initial password** of at least 12 characters and keep it somewhere private. Select **Auditor** and a **Department**, then click **Add employee**. Look for **Employee and Keycloak login created.**

3. **Sign in as the employee.** At [Enterprise IT](http://localhost:8080/), click **Sign out**, then **Sign in with Keycloak**. Enter the sign-in name and password you chose in step 2, and click **Sign In**. The employee should see **Documents**.

4. **Create a rule.** Open [Shield](https://localhost:8098/). In your local `shield/.env`, find `SHIELD_ADMIN_TOKEN` and paste only the value after `=` into **Admin token**. Click **Sign in**, then **AI rule builder → Groq AI**. Select `document-service` and `documents.download`. In **When should Shield block a request?**, type `Allow one document download per user in 60 seconds. Count every attempt. Block when request_count > 1.` Click **Draft with Groq**. Check for **more than 1 attempts** and **1 minute per user** in the draft preview. Click **Approve and publish**, then **OK**. Look for the **Published** message.

5. **Break the rule.** Wait at least 25 seconds after publishing. Go back to the employee tab at [Enterprise IT](http://localhost:8080/) and click **Documents**. On the same sample file, click **Download** twice within 60 seconds. The first download should finish. Shield should record one block for the second. Choose a sample document shown in the current Documents list.

6. **Read the two agents’ results.** In [Shield](https://localhost:8098/), click **Decision log → Refresh**. Expand the newest `block` row labeled `documents.download`. Click **Open report**. The page refreshes while the agents work. Read **What the AI recommends** and **Did the reviewer agree?**, then record a reason under **My decision**.

### Run the one-case probe

For a command-line demo on the sample stack, enter the sample Keycloak password when prompted. The existing probe publishes a demo rule, triggers one case, and waits for its reviewed report. Use the Decision log to approve the report and pause the demo rule afterward.

```powershell
$env:ENTERPRISE_IT_TEST_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Sample Keycloak password' -AsSecureString)).Password
.\agents\investigator\.venv\Scripts\python.exe -B verify-enterprise-shield.py --username imane.bennis --timeout 3600
$env:ENTERPRISE_IT_TEST_PASSWORD = $null
```

## Verification

Verified automatic first realm import on Keycloak 26.8.2 using the committed Enterprise IT fixture and isolated storage. Keycloak reported `Realm 'enterprise-it' imported`. All ten directory tokens passed verification, and the seeded offboarding client returned HTTP 200. A full cold launch of all applications and databases has not been tested.

The full browser walkthrough was previously exercised on the running stack with real Redis, RabbitMQ, and Groq. The first download completed, the second recorded a Redis count of two, and the admin approval persisted. See [PROGRESS.md](PROGRESS.md) for the run and case ID. The 13-case evaluation remains paused.
