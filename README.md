# Spring Shield RASP

## Run on this PC

Open PowerShell in the Spring Shield RASP folder with Docker Desktop running. The launcher uses Java, Maven, Node and Python already installed on the PC. To use the existing Enterprise IT local sample volumes, run:

```powershell
.\start-spring-shield.ps1 -LocalSampleData
```

Use `-SkipBuild` to start from artifacts already built by the launcher. The launcher preserves Docker volumes. It generates local credentials on the first start and reads Groq from the existing ignored `agents/investigator/.env`.

- Enterprise IT: <http://localhost:8080/>. Sign in through Keycloak with a user in the running realm. An existing realm can keep older account names when sample fixture files change.
- Shield: <https://localhost:8098/>. Use `SHIELD_ADMIN_TOKEN` from the ignored `shield/.env`. The local HTTPS certificate is `shield/data/tls/localhost.pem`. For local browser trust, trust this certificate through your OS or browser certificate settings. It is self-signed for this PC.
- Document service credential: `SHIELD_DOCUMENT_TOKEN` in the same ignored file. The launcher configures it in the service. Keep it server-side. The **Service keys** tab shows the number of connected instances and opens the service’s rules.
- Groq agent runtime: the timestamped `enterprise-shield-worker-*.err.log` and `*.out.log` files in `agents/investigator/runtime/`. Pass `-RestartWorker` to reload the worker, optionally with `-GroqModel openai/gpt-oss-120b`. The worker uses the existing case database and durable RabbitMQ queues.

## Walk through the document workflow

1. Sign in to Enterprise IT as a company admin. In **Company & employees**, create a user with a department, role, sign-in name and initial password. Sign out and sign in as that employee. The auditor and finance roles can read authorized documents.
2. Sign in to Shield. Select **AI rule builder → document-service → documents.download**. Ask for a rolling limit of 12 authorized download attempts per user per second. Check that the preview has a one-second window, an unconditional count filter, and blocks when `request_count > 12`. Approve the draft to publish its version.
3. Generate a burst of 13 authorized downloads. The automated local verification uses a real account and document, asks Groq for a draft, checks the proposed parameters, publishes it and prints its actual response codes. Set `ENTERPRISE_IT_TEST_PASSWORD` privately for the selected account and run:

   ```powershell
   .\agents\investigator\.venv\Scripts\python.exe -B verify-enterprise-shield.py --username alpha-auditor
   ```

4. In Shield **Decision log**, expand the incident and use **View or refresh investigation**. After the Investigator and Reviewer finish, inspect both outputs and give an approval or rejection with a reason. The case decision is recorded separately from rule publication.

Use authorized, non-sensitive data for workflows involving hosted Groq. The local stack automatically sends recorded Shield blocks from the integrated document service to the dedicated case broker. Confirm account names and verified coverage in PROGRESS.md.
