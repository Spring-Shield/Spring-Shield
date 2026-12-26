# Spring Shield Investigator and Reviewer

**Start with the [two-agent Groq run guide](../README.md).** The worker and direct commands now run both agents. The orchestrator owns all RabbitMQ communication.

The Investigator reads cases and rules from Shield. **A rule version** is the exact revision Shield used to make a decision. **A case revision** is a saved snapshot of what was known about a case. New evidence can produce a new snapshot and a new report.

RabbitMQ carries messages. SQLite stores the rule versions, case revisions, and reports on the PC running the Investigator. Ollama runs the Qwen model locally. The event lookup includes the exact evaluated rule versions when they fit in the model's input. The model can use smaller rule lookups for larger cases. The model selects evidence record IDs separately. The Investigator receives selected evidence. The separate Reviewer receives the full original scoped case, including evidence and evaluated rules within the review budget. A proposed rule revision is saved in the report for human review.

## Open the project on your PC

1. Open **VS Code**. Go to **File → Open Folder**.
2. Open `C:\Users\HP\Desktop\Spring Shield RASP\agents\investigator`.
3. Go to **Terminal → New Terminal**. Use a PowerShell terminal.
4. Confirm that the terminal is in the correct folder.

   ```powershell
   Get-Location
   ```

   The path should end with `Spring Shield RASP\agents\investigator`.

## Check Python, Ollama, and RabbitMQ

1. Check Python.

   ```powershell
   python --version
   Test-Path .\.venv\Scripts\python.exe
   ```

   I created the environment on this PC. The second command should print `True`. If it prints `False`, run these commands in the same terminal.

   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

   The environment is a folder containing the project's Python setup. Run the pip install command above even for an existing environment to add LangGraph and SQLite checkpoints.

2. In the Windows Start menu, open **Ollama**. Then check the available model from PowerShell.

   ```powershell
   (Invoke-RestMethod 'http://127.0.0.1:11434/api/tags').models | Select-Object name
   ```

   If the command cannot connect, give Ollama a moment to start and try again. If `qwen3:8b` is missing, download it.

   ```powershell
   ollama pull qwen3:8b
   ```

   If PowerShell cannot find `ollama`, use the installed executable.

   ```powershell
   & "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" pull qwen3:8b
   ```

3. Open **Docker Desktop** and wait for its engine to start. Start the Investigator's RabbitMQ service.

   ```powershell
   docker compose up -d --wait
   docker compose ps
   ```

   The RabbitMQ container should show as healthy. The local broker uses port 5673. This setup starts just the Investigator's broker.

## Run a case with two rules

This example sends a new app, rule versions, and a case through the same message format a Shield publisher uses. It starts with a fresh database so you can repeat it and see a new investigation each time.

1. In the VS Code terminal, set the database filename for this run.

   ```powershell
   $investigatorDb = ".\runtime\presentation-$(Get-Date -Format 'yyyyMMdd-HHmmss').sqlite3"
   ```

2. Send the complete case file to RabbitMQ.

   ```powershell
   .\.venv\Scripts\python.exe agent.py --database $investigatorDb submit .\fixtures\integration_messages.json
   ```

   PowerShell should display `Processed 5 input message(s).` RabbitMQ now has three rule versions, one case, and one alert.

3. Start the Investigator and wait for one completed report.

   ```powershell
   .\.venv\Scripts\python.exe agent.py --database $investigatorDb worker --once
   ```

   Qwen runs on your PC. On this PC, a live investigation can take a few minutes. Leave the terminal open until you see the JSON report.

4. Display the saved report in an easier-to-read format.

   ```powershell
   .\.venv\Scripts\python.exe agent.py --database $investigatorDb --application equipment-workshop --company north-campus report loan-042 --revision 1
   ```

5. In the report, inspect these fields.

   | Field | What to check |
   | --- | --- |
   | `recorded_decision` | Shield recorded a block. |
   | `rules_examined` | The Investigator should read `membership-current@1` and `loan-term@2`. Version 3 of the loan rule is stored too. The case used version 2. |
   | `decisive_rules` | The loan-duration rule caused the block. |
   | `evidence_ids` | These are the evidence records the model cites from the records it actually looked up. |
   | `rule_draft` | A proposal appears here if the model has supporting evidence and requests changes to explicitly editable fields. A draft never becomes a published rule through this app. |

The case is about an active member who asked for an eight-day equipment loan. Version 2 of the loan rule allowed five days. The Investigator can explain an existing decision while preserving the original rule version.

## Try the original Enterprise IT cases

The sample catalog has the original 60 rules, one older rule version, and 13 incidents. Load them explicitly when you want to test them.

```powershell
$enterpriseTestDb = ".\runtime\enterprise-test-$(Get-Date -Format 'yyyyMMdd-HHmmss').sqlite3"
.\.venv\Scripts\python.exe agent.py --database $enterpriseTestDb seed
.\.venv\Scripts\python.exe agent.py --database $enterpriseTestDb publish finance-partial-delivery
.\.venv\Scripts\python.exe agent.py --database $enterpriseTestDb worker --once
```

For this case, the records show that an invoice was blocked because only part of the order had arrived. The relevant rule requires full delivery. The `direct` command is an alternative for a stored case when you only want to test Ollama and SQLite.

## Connect your teammate's Shield publisher

Your teammate can start with [the complete JSON message example](fixtures/integration_messages.json). From the terminal, `submit` publishes that same JSON to the queue. A Shield publisher can send each message directly to the RabbitMQ queue `shield.investigator.v2`. Publish the rule records and case first, then publish the alert. Only trusted Shield publishers should have write access to this queue.

| Message type | Required contents |
| --- | --- |
| `rule` | `schema_version: 2`, `type: "rule"`, and `scope` with `application` and `company`. The `rule` object has `id`, `version`, `title`, and a JSON object called `definition`. Optional `parameters` are named values, and optional `editable` lists the parameter names on which the agent may draft changes. |
| `case` | The same envelope and a `case` with `id`, `revision`, `service`, `action`, `decision`, a list of `evaluations`, and a list of `evidence` records. Each evaluation names `rule_id`, exact `version`, and `result`. Set `decisive: true` on a rule whose block caused the decision. Each evidence record has an `id` and `data`. |
| `alert` | The same envelope, with `incident_id` and the exact case `revision` to investigate. |

Rule IDs and case IDs are scoped to their application and company. Revisions start at 1. Once a version or revision is written, its content stays fixed. To correct the rule or add evidence to a case, publish a new version or a new case revision. Send a new alert for the new case revision. This preserves the earlier report and allows the new one to reflect the newly available evidence.

For continuous work, run `agent.py worker` without `--once`. If the case or a rule arrives late, or Ollama is temporarily unavailable, the worker gives other messages a chance to finish and retries the delayed alert. The default is five retries at 15-second intervals after the first attempt. After that, RabbitMQ holds it in the failed queue for review.

For a different broker, set `INVESTIGATOR_AMQP_URL` in the publisher and worker environments. Configure credentials and queue permissions for the shared broker. The included Compose setup binds to your PC and is intended for local work. The Java Shield team still needs to connect its own publisher to this format.

## Switch between Ollama, Groq, and OpenRouter

The Investigator uses Ollama unless you select a different provider. Groq and OpenRouter run the model on their servers. Start with the fictional cases below. Hosted review sends the full scoped case and its evaluated rules to the selected provider. Use authorized data only.

From the Investigator folder, pick one provider in PowerShell. Enter its API key when asked. The command hides the key while you type and keeps it in this terminal session.

**Groq** uses `openai/gpt-oss-20b` by default. [Create a Groq key](https://console.groq.com/keys)

```powershell
$env:GROQ_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Groq API key' -AsSecureString)).Password
$investigatorProvider = 'groq'
```

**OpenRouter** uses `openrouter/free` by default. It only accepts the free router or model IDs ending in `:free`. [Create an OpenRouter key](https://openrouter.ai/settings/keys)

```powershell
$env:OPENROUTER_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'OpenRouter API key' -AsSecureString)).Password
$investigatorProvider = 'openrouter'
```

**Automatic switch:** Set `$investigatorProvider = 'groq-first'` with just your Groq key. OpenRouter is optional. Without its key, the worker uses only Groq and follows the usual retry policy on rate limits. With both keys, if Groq returns HTTP 429 (a usage limit), the Investigator retries that request using `openrouter/free` and keeps using OpenRouter until you restart the worker or start a new direct run. Other errors, such as an invalid key, are reported as errors.

Run the same case with the provider you selected. Use a fresh database each time you compare models. An existing database can return an earlier report for the same case revision.

```powershell
$investigatorDb = ".\runtime\$investigatorProvider-$(Get-Date -Format 'yyyyMMdd-HHmmss').sqlite3"
.\.venv\Scripts\python.exe agent.py --database $investigatorDb seed
.\.venv\Scripts\python.exe agent.py --database $investigatorDb --provider $investigatorProvider direct finance-partial-delivery
```

Look for the `model` field in the report to confirm the selected provider. To use RabbitMQ, pass the same `--provider` option to `worker --once`. Return to local mode with `--provider ollama`.

## Check the automated tests

```powershell
.\.venv\Scripts\python.exe -B -m unittest -v
```

These tests check the original 120 rule inputs, intake of a new application, case history, delayed retry behavior, scoped lookups, and draft validation. They use scripted model responses. Steps in **Run a case with two rules** exercise the real broker and local model.

## Where the code lives

- `agent.py` forwards existing commands to the LangGraph orchestrator in ../orchestrator.
- `contract.py` validates incoming JSON.
- `storage.py` keeps the exact rule versions, case snapshots, and reports.
- `investigation.py` provides Qwen's tools and checks its report and draft.
- `sample_data.py` loads the old examples only when you run `seed`.
