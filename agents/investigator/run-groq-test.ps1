$ErrorActionPreference = 'Stop'
Set-Location "C:\Users\HP\Desktop\Spring Shield RASP\agents\investigator"

$db = ".\runtime\my-groq-$(Get-Date -Format 'yyyyMMdd-HHmmss').sqlite3"
Write-Host "`n1/2 Loading sample data..."
& .\.venv\Scripts\python.exe -B agent.py --database $db seed

Write-Host "`n2/2 Running real Groq investigation..."
& .\.venv\Scripts\python.exe -B agent.py --database $db --provider groq direct finance-partial-delivery

Write-Host "`nDone. Press Enter to close."
Read-Host
