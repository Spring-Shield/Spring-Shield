# Spring Shield · Investigator, Reviewer and LLM Judge

The **orchestrator** reads RabbitMQ. The **Investigator** suggests a response. The **Decision Reviewer** independently loads the original records, checks the proposal and asks a separate model call to assess the reasoning. LangGraph decides what happens next. The [LLM Judge](llm-judge/README.md) independently evaluates the Reviewer on demand, outside the delivery path. A human makes the final decision. Nothing activates a rule.

## Run one case on Windows with Groq

1. Open Docker Desktop. Wait until it is running. Open VS Code and select Terminal → New Terminal → PowerShell. Use the same terminal throughout. Copy commands only.
2. Open the existing project and install the current dependencies. Python 3.13 was used for the tests.

```powershell
cd "$HOME\Desktop\Spring Shield RASP\agents\investigator"
if (!(Test-Path .\.venv\Scripts\python.exe)) { python -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
docker compose up -d --wait
docker compose ps
```

3. Confirm the broker is healthy. Stop any previous single-agent worker before using this queue. Use an empty test queue or a separate broker. A fresh database does not empty RabbitMQ.
4. If your terminal already has GROQ_API_KEY, skip this command. Otherwise enter the key privately. Never put it in the repository.

```powershell
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Groq key' -AsSecureString)).Password
```

5. This example sends fictional data. Hosted review sends the entire scoped case, evidence, rule definitions and proposal to the provider. Use only authorized records. Each attempt uses several API calls and can consume provider quota. Both agents use the selected provider. Groq defaults to openai/gpt-oss-20b. Set --reviewer-model before worker to select another available review model. No OpenRouter key is required.
6. Submit three rule versions, one case and an alert. Expect five messages. Run one complete investigation.

```powershell
$db = ".\runtime\review-$(Get-Date -Format yyyyMMdd-HHmmss).sqlite3"
.\.venv\Scripts\python.exe agent.py --database $db submit .\fixtures\integration_messages.json
.\.venv\Scripts\python.exe agent.py --database $db --provider groq worker --once
```

7. Inspect the administrator inbox and open the exact report. The scope identifies the application and company.

```powershell
.\.venv\Scripts\python.exe agent.py --database $db --application equipment-workshop --company north-campus inbox
.\.venv\Scripts\python.exe agent.py --database $db --application equipment-workshop --company north-campus report loan-042 --revision 1
```

Look at **history** for every proposal and review, **review.reason** for the latest explanation, **corrections** for the number of rewrites, and **status** for the next action. The example uses loan-term version 2 even though version 3 exists. A real model can return different conclusions. Check the facts before acting.

| Status | Administrator action |
| --- | --- |
| awaiting_admin_approval | The reviewer accepted the suggestion. Decide whether to use it. |
| corrections_exhausted | Inspect the original attempt and two corrections. Automatic rewriting stopped. |
| needs_evidence | Supply a new case revision and matching alert when the missing evidence arrives. |
| rejected | Read the rejection reason. No automatic rewrite. |
| stale_draft | A new rule version appeared during review. Check the current version. |

## Delivery and recovery

- [Orchestrator](orchestrator/graph.py) keeps scoped case references, proposals, feedback and review history in SQLite LangGraph checkpoints. It resumes incomplete work and returns completed reviews for duplicate alerts. Keep the database and its sidecar files together on a local disk. Use one worker and database per input queue. Graph writes are serialized per local database. This deployment is not a distributed cluster.
- [RabbitMQ adapter](orchestrator/rabbitmq.py) consumes shield.investigator.v2. Technical failures use .retry at 15-second intervals for up to five retries. Invalid inputs and exhausted technical failures go to .failed. A technical retry does not count as an Investigator correction. Restart the worker after a broker disconnection.
- [Reviewer](decision-reviewer/reviewer.py) checks IDs, scope, citations, editable parameters and rule versions. It uses independent records and a new prompt. Large review requests above 12,000 UTF-8 bytes are routed to manual review. Invalid model verdicts cannot approve a proposal. Model review can still miss errors.
- Reports and admin inbox entries are saved in one SQLite transaction. The worker publishes a persistent JSON envelope with type admin_review, investigation_id and report to **shield.admin.review.v1** before acknowledging the input alert. The administrator service should deduplicate by investigation_id. A crash between broker confirmation and recording publication can produce a duplicate. Published means accepted by RabbitMQ, not opened by a person.
- The local inbox command reads SQLite. The direct command also runs both agents but writes only the local inbox. Publish the same alert through the worker to deliver an unpublished report. Legacy single-agent reports are re-evaluated on the next alert. Use trusted local access and restrict RabbitMQ permissions because the admin queue contains reports across companies.
- No admin UI, external notification service, Java publisher or enforcement action is included. See [input contract and provider options](investigator/README.md).

## Compare all 13 cases through RabbitMQ

With the broker running and Groq configured, run this from investigator. This uses connection-private queues for all three agents and leaves normal queues untouched.

```powershell
.\.venv\Scripts\python.exe evaluate.py --rabbitmq --provider groq
```

See the [full comparison guide](llm-judge/README.md#full-rabbitmq-comparison-with-groq) for the scoring rules and report.

## Tests

Run inside investigator. The standard suite uses local scripted model replies and temporary databases. The HTTP test starts a temporary server on loopback.

```powershell
.\.venv\Scripts\python.exe -m unittest -v
```

Set SHIELD_TEST_BROKER to a test AMQP URL for the optional real RabbitMQ test. It creates temporary queues. Set SHIELD_DISPOSABLE_CLI_BROKER only on a disposable, empty broker to also exercise the real CLI worker on the normal queue names. It leaves a test message on the admin queue. Neither setting makes a live Groq request.
