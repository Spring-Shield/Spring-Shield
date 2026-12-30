$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    Push-Location console
    try {
        npm.cmd ci --no-audit --no-fund
        if ($LASTEXITCODE -ne 0) { throw 'Angular dependency installation failed.' }
        npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Angular build failed.' }
    } finally { Pop-Location }
    mvn.cmd -ntp clean install
    if ($LASTEXITCODE -ne 0) { throw 'Shield build or tests failed.' }
} finally { Pop-Location }
