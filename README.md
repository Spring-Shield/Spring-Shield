# Spring Shield RASP

Spring Shield protects the Enterprise IT services at runtime. Use the Shield console to manage versioned rules and review incidents investigated through RabbitMQ and Groq.

## Install on Windows

1. Start Docker Desktop in Linux-container mode. Install PowerShell 7, a JDK that can target Java 21 and includes `keytool`, Maven, Node.js with npm, and Python with `venv` and `pip`. This PC uses Maven 3.9, Node 24, and Python 3.13.
2. Put the Enterprise IT checkout at `enterprise-it-platform/` inside the Spring Shield checkout. They are separate Git repositories. Use Enterprise IT commit `626e9db` or a descendant that retains the directory integration.
3. Keep your existing `agents/investigator/.env`. For a new checkout, set `GROQ_API_KEY` in that file. The launcher builds both frontends and the Java services, installs the worker requirements in a local virtual environment on first use, and generates `shield/.env`.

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
| Enterprise IT | [http://localhost:8080/](http://localhost:8080/) | **Sign in with Keycloak**. With sample data, use `alpha-admin` and the password in the [Enterprise IT demo guide](enterprise-it-platform/DEMO_GUIDE.md). |
| Shield console | [https://localhost:8098/](https://localhost:8098/) | Paste `SHIELD_ADMIN_TOKEN` from `shield/.env`. For local HTTPS, configure browser trust using the project certificate at `shield/data/tls/localhost.pem`. |
| Keycloak | [http://localhost:8180/](http://localhost:8180/) | Enterprise IT realm and sign-in. |
| Service discovery | [http://localhost:8761/](http://localhost:8761/) | Check Eureka service registration. |

Use **Service keys** in the Shield console to check connected services. The launcher configures the application token `SHIELD_APPLICATION_TOKEN` and the service tokens `SHIELD_*_TOKEN` from `shield/.env`. Keep those values on the server. Worker logs are under `agents/investigator/runtime/`. Use `-RestartWorker` with the start command to reload its configuration.

## Short browser walkthrough

1. Sign in to Enterprise IT as `alpha-admin`. Open **Company & employees → Add an employee with a login**. Fill out the form, choose **Auditor** and a department, and click **Add employee**. Sign out, sign in as the new employee, and open **Documents**.
2. In Shield, open **AI rule builder**, select **Groq AI**, `document-service`, and `documents.download`. Ask for two downloads per user in 60 seconds, counting every attempt and blocking when `request_count > 2`. Click **Draft with Groq**, check the preview, and click **Approve and publish**. Confirm publication.
3. Open **Rule library**, find the new rule, and click **Edit**. Describe a change to one allowed download per user in the same 60-second window. Click **Preview revision with Groq**. Verify the preview blocks when `request_count > 1`, then click **Approve and publish** and confirm. Wait about 25 seconds for the rule to sync.
4. In the Auditor’s **Documents** tab, click **Download** twice on the same sample document within 60 seconds. A fresh sample install includes `demo-dock-invoice.txt`. The first download should complete and the second should produce a block.
5. In Shield, click **Decision log → Refresh**, expand the new `documents.download` block, and click **View or refresh investigation**. When the report is independently reviewed, enter a **Decision reason** and click **Approve report**. Confirm **Admin decision: approved**. To pause the test rule, edit it in **Rule library**, clear **Active**, then **Save draft → Approve and publish**.

### Run the one-case probe

For a command-line demo on the sample stack, enter the sample Keycloak password when prompted. The existing probe publishes a demo rule, triggers one case, and waits for its reviewed report. Use the Decision log to approve the report and pause the demo rule afterward.

```powershell
$env:ENTERPRISE_IT_TEST_PASSWORD = [System.Net.NetworkCredential]::new('', (Read-Host 'Sample Keycloak password' -AsSecureString)).Password
.\agents\investigator\.venv\Scripts\python.exe -B verify-enterprise-shield.py --username alpha-auditor --timeout 3600
$env:ENTERPRISE_IT_TEST_PASSWORD = $null
```

## Verification

Verified automatic first realm import on Keycloak 26.8.2 using the committed Enterprise IT fixture and isolated storage. Keycloak reported `Realm 'enterprise-it' imported`. All ten directory tokens passed verification, and the seeded offboarding client returned HTTP 200. A full cold launch of all applications and databases has not been tested.

The full browser walkthrough was previously exercised on the running stack with real Redis, RabbitMQ, and Groq. The first download completed, the second recorded a Redis count of two, and the admin approval persisted. See [PROGRESS.md](PROGRESS.md) for the run and case ID. The 13-case evaluation remains paused.
