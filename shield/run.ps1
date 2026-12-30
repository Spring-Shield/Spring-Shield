$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
$generated = $false
try {
    $jar = 'shield-server/target/shield-server-1.0.0-SNAPSHOT.jar'
    if (!(Test-Path -LiteralPath $jar)) { throw 'Run build.ps1 first.' }
    if (!$env:SHIELD_ADMIN_TOKEN) {
        $bytes = New-Object byte[] 32
        $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $random.GetBytes($bytes) } finally { $random.Dispose() }
        $env:SHIELD_ADMIN_TOKEN = [Convert]::ToBase64String($bytes)
        $generated = $true
        Write-Host 'Local sign-in token for this run only. Keep this terminal private.'
        Write-Host $env:SHIELD_ADMIN_TOKEN
    }
    Write-Host 'When the server starts, open http://127.0.0.1:8098/'
    java -jar $jar
    if ($LASTEXITCODE -ne 0) { throw 'Shield server exited with an error.' }
} finally {
    if ($generated) { Remove-Item Env:SHIELD_ADMIN_TOKEN }
    Pop-Location
}
