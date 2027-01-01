[CmdletBinding()]
param(
    [string]$MavenRepository = (Join-Path $env:USERPROFILE '.m2/repository'),
    [switch]$SkipBuild,
    [switch]$LocalSampleData,
    [switch]$ProtectDirectory,
    [switch]$PreserveContainers,
    [switch]$RestartWorker,
    [string]$GroqModel
)
$ErrorActionPreference = 'Stop'
$enterprise = Join-Path $PSScriptRoot 'enterprise-it-platform'
$shield = Join-Path $PSScriptRoot 'shield'
$investigator = Join-Path $PSScriptRoot 'agents/investigator'
$environmentFile = Join-Path $shield '.env'
$data = Join-Path $shield 'data'
$tls = Join-Path $data 'tls'
$runtime = Join-Path $investigator 'runtime'
$directoryMarker = Join-Path $data 'directory/enabled'
$preservedState = Join-Path $data 'directory/preserved-rollout.json'
$preserveRollout = $PreserveContainers -or (Test-Path -LiteralPath $preservedState -PathType Leaf)
$directoryEnabled = $ProtectDirectory -or (Test-Path -LiteralPath $directoryMarker -PathType Leaf) -or (Test-Path -LiteralPath $preservedState -PathType Leaf)
if ($preserveRollout -and !$directoryEnabled) { throw '-PreserveContainers requires the directory protection rollout.' }
function Invoke-Checked([string]$Command, [string[]]$Arguments) {
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Command failed with exit code $LASTEXITCODE." }
}
function Assert-DirectoryArtifact([string]$Path, [string]$Entry, [string]$NestedJar = '', [string]$Marker = '') {
    $outer = [IO.Compression.ZipFile]::OpenRead($Path)
    $inner = $null
    try {
        $source = $outer
        if ($NestedJar) {
            $embedded = $outer.GetEntry("BOOT-INF/lib/$NestedJar")
            if (!$embedded) { throw "Directory rollout needs a rebuilt artifact at $Path" }
            $inner = [IO.Compression.ZipArchive]::new($embedded.Open())
            $source = $inner
        }
        $resource = $source.GetEntry($Entry)
        if (!$resource) { throw "Directory rollout needs a rebuilt artifact at $Path" }
        if ($Marker) {
            $reader = [IO.StreamReader]::new($resource.Open(), [Text.Encoding]::Latin1)
            try {
                if (!$reader.ReadToEnd().Contains($Marker)) { throw "Directory rollout needs a rebuilt gateway at $Path" }
            } finally { $reader.Dispose() }
        }
    } finally {
        if ($inner) { $inner.Dispose() }
        $outer.Dispose()
    }
}
function Import-ProjectEnvironment([string]$File) {
    foreach ($line in Get-Content -LiteralPath $File) {
        if ($line -match '^\s*([A-Z][A-Z0-9_]*)\s*=\s*(.*)$') {
            $value = $Matches[2].Trim().Trim('"', "'")
            [Environment]::SetEnvironmentVariable($Matches[1], $value, 'Process')
        }
    }
}
foreach ($directory in @($tls, (Join-Path $data 'live'), $runtime)) {
    New-Item -ItemType Directory -Path $directory -Force | Out-Null
}
$names = 'SHIELD_ADMIN_TOKEN', 'SHIELD_APPLICATION_TOKEN', 'SHIELD_DOCUMENT_TOKEN', 'SHIELD_SUPPORT_TOKEN', 'SHIELD_EQUIPMENT_TOKEN', 'SHIELD_AUDIT_TOKEN', 'SHIELD_PURCHASING_TOKEN', 'SHIELD_SUPPLIER_TOKEN', 'SHIELD_NOTIFICATION_TOKEN', 'SHIELD_FINANCE_TOKEN', 'SHIELD_SOFTWARE_TOKEN', 'SHIELD_TLS_PASSWORD', 'SHIELD_REDIS_PASSWORD', 'SHIELD_BROKER_PASSWORD'
if ($directoryEnabled) { $names += 'SHIELD_COMPANY_TOKEN' }
$existingEnv = if (Test-Path -LiteralPath $environmentFile) { [IO.File]::ReadAllText($environmentFile) } else { '' }
$auditSources = @($environmentFile, (Join-Path $enterprise '.env'), (Join-Path $investigator '.env')) |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
$hasAuditKey = [bool]$env:AUDIT_INGEST_KEY
if (!$hasAuditKey -and $auditSources) {
    $hasAuditKey = Select-String -LiteralPath $auditSources -Pattern '^\s*AUDIT_INGEST_KEY\s*=\s*[^\s#]' -Quiet
}
if (!$hasAuditKey) { $names += 'AUDIT_INGEST_KEY' }
$entries = foreach ($name in $names) {
    if ($existingEnv -notmatch ('(?m)^\s*' + $name + '\s*=')) {
        $secret = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
        "$name=$secret"
    }
}
if ($entries) { [IO.File]::WriteAllText($environmentFile, ($existingEnv.TrimEnd() + "`n" + ($entries -join "`n")).TrimStart() + "`n") }
Import-ProjectEnvironment (Join-Path $investigator '.env')
Import-ProjectEnvironment $environmentFile
if ($GroqModel) {
    $env:INVESTIGATOR_MODEL = $GroqModel
    $env:SHIELD_REVIEWER_MODEL = $GroqModel
    $env:SHIELD_DRAFT_MODEL = $GroqModel
}
if (!$env:GROQ_API_KEY) { throw 'GROQ_API_KEY is missing from agents/investigator/.env.' }
$keytool = (Get-Command keytool.exe -ErrorAction SilentlyContinue).Source
if (!$keytool) {
    $javaSettings = & java '-XshowSettings:properties' '-version' 2>&1
    $javaHomeLine = $javaSettings | Select-String '^\s*java\.home\s*=' | Select-Object -First 1
    if (!$javaHomeLine) { throw 'Set JAVA_HOME to a JDK installation that includes keytool.' }
    $keytool = Join-Path (($javaHomeLine.Line -split '=',2)[1].Trim()) 'bin/keytool.exe'
}
$identity = Join-Path $tls 'identity.p12'
$trust = Join-Path $tls 'public-trust.p12'
$certificate = Join-Path $tls 'localhost.pem'
if (!(Test-Path -LiteralPath $identity)) {
    Invoke-Checked $keytool @('-genkeypair','-alias','shield','-keyalg','RSA','-keysize','3072','-validity','365',
        '-dname','CN=localhost','-ext','SAN=dns:localhost,dns:shield-host,ip:127.0.0.1','-storetype','PKCS12',
        '-keystore',$identity,'-storepass:env','SHIELD_TLS_PASSWORD')
}
if (!(Test-Path -LiteralPath $certificate)) {
    Invoke-Checked $keytool @('-exportcert','-rfc','-alias','shield','-keystore',$identity,
        '-storepass:env','SHIELD_TLS_PASSWORD','-file',$certificate)
}
if (!(Test-Path -LiteralPath $trust)) {
    Invoke-Checked $keytool @('-importcert','-noprompt','-alias','shield','-file',$certificate,
        '-keystore',$trust,'-storetype','PKCS12','-storepass','changeit')
}
if (!$SkipBuild) {
    Push-Location (Join-Path $shield 'console')
    try {
        if (!(Test-Path 'node_modules/@angular/cli')) { Invoke-Checked npm.cmd @('ci') }
        Invoke-Checked npm.cmd @('run','build')
    } finally { Pop-Location }
    $mavenOptions = @("-Dmaven.repo.local=$MavenRepository",'-B','-ntp','-DskipTests','-Dmaven.jar.forceCreation=true')
    Invoke-Checked mvn ($mavenOptions + @('-f',(Join-Path $shield 'pom.xml'),'install'))
    $frontend=Join-Path $enterprise 'frontend'
    Push-Location $frontend
    try {
        if (!(Test-Path 'node_modules/@angular/cli')) { Invoke-Checked npm.cmd @('ci') }
        Invoke-Checked npm.cmd @('run','build')
    } finally { Pop-Location }
    Invoke-Checked mvn ($mavenOptions + @('-f',(Join-Path $enterprise 'infrastructure/api-gateway/pom.xml'),'-Pangular-ui','package'))
    Invoke-Checked mvn ($mavenOptions + @('-f',(Join-Path $enterprise 'shield-integration/pom.xml'),'install'))
    foreach ($module in @('infrastructure/config-server','services/document-service','services/company-employee-service','services/it-support-service','services/software-access-service','services/finance-service','services/notification-service','services/supplier-service','services/purchasing-service','services/audit-service','services/equipment-service')) {
        Invoke-Checked mvn ($mavenOptions + @('-f',(Join-Path $enterprise "$module/pom.xml"),'package'))
    }
}
$artifacts = @(
    (Join-Path $shield 'shield-server/target/shield-server-1.0.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'infrastructure/config-server/target/config-server-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/document-service/target/document-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/company-employee-service/target/company-employee-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'infrastructure/api-gateway/target/api-gateway-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/it-support-service/target/it-support-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/software-access-service/target/software-access-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/finance-service/target/finance-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/notification-service/target/notification-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/supplier-service/target/supplier-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/purchasing-service/target/purchasing-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/audit-service/target/audit-service-0.1.0-SNAPSHOT.jar'),
    (Join-Path $enterprise 'services/equipment-service/target/equipment-service-0.1.0-SNAPSHOT.jar')
)
foreach ($artifact in $artifacts) {
    if (!(Test-Path -LiteralPath $artifact -PathType Leaf)) { throw "Build required. Missing $artifact" }
}
$deployment = Join-Path $data 'deploy'
New-Item -ItemType Directory -Path $deployment -Force | Out-Null
$buildKeys = 'SHIELD_HOST_BUILD', 'SHIELD_CONFIG_BUILD', 'SHIELD_DOCUMENT_BUILD', 'SHIELD_COMPANY_BUILD', 'SHIELD_GATEWAY_BUILD', 'SHIELD_SUPPORT_BUILD', 'SHIELD_SOFTWARE_BUILD', 'SHIELD_FINANCE_BUILD', 'SHIELD_NOTIFICATION_BUILD', 'SHIELD_SUPPLIER_BUILD', 'SHIELD_PURCHASING_BUILD', 'SHIELD_AUDIT_BUILD', 'SHIELD_EQUIPMENT_BUILD'
for ($index = 0; $index -lt $artifacts.Count; $index++) {
    if ($directoryEnabled) {
        $artifact = $artifacts[$index]
        switch ($buildKeys[$index]) {
            'SHIELD_HOST_BUILD' { Assert-DirectoryArtifact $artifact 'shield-company-policies.json' 'shield-host-starter-1.0.0-SNAPSHOT.jar' }
            'SHIELD_COMPANY_BUILD' { Assert-DirectoryArtifact $artifact 'BOOT-INF/classes/com/enterpriseit/company/service/CompanyContextResolver.class' }
            'SHIELD_GATEWAY_BUILD' { Assert-DirectoryArtifact $artifact 'BOOT-INF/classes/com/enterpriseit/gateway/security/EmployeeActivity.class' -Marker 'enterprise.directory.enabled' }
            'SHIELD_CONFIG_BUILD' { }
            default { Assert-DirectoryArtifact $artifact 'com/enterpriseit/shield/DirectoryAuthorization.class' 'shield-integration-0.1.0-SNAPSHOT.jar' }
        }
    }
    $hash = (Get-FileHash -LiteralPath $artifacts[$index]).Hash
    $deployed = Join-Path $deployment "$hash.jar"
    if (!(Test-Path -LiteralPath $deployed)) { Copy-Item -LiteralPath $artifacts[$index] -Destination $deployed }
    if ((Get-FileHash -LiteralPath $deployed).Hash -ne $hash) { throw "Deployment artifact changed during packaging: $hash" }
    [Environment]::SetEnvironmentVariable($buildKeys[$index], $hash, 'Process')
}
$compose = @('compose','--project-directory',$enterprise,'-p','enterprise-it-platform','-f',(Join-Path $enterprise 'docker-compose.yml'))
if ($LocalSampleData) { $compose += @('-f',(Join-Path $enterprise 'compose.demo.yml')) }
$compose += @('-f',(Join-Path $PSScriptRoot 'compose.shield.yml'))
if ($directoryEnabled) {
    $prepareAccounts = Join-Path $PSScriptRoot 'prepare-directory-accounts.ps1'
    & $prepareAccounts -Mode PrepareStartup
    $accounts = [IO.File]::ReadAllText((Join-Path $data 'directory/accounts-import.json')) | ConvertFrom-Json
    foreach ($account in $accounts.clients) {
        $service = $account.clientId.Substring('shield-directory-'.Length)
        $envName = 'SHIELD_DIRECTORY_' + $service.ToUpperInvariant().Replace('-', '_') + '_SECRET'
        [Environment]::SetEnvironmentVariable($envName, $account.secret, 'Process')
    }
    $compose += @('-f',(Join-Path $PSScriptRoot 'compose.directory.yml'))
    if (!$preserveRollout) {
        Invoke-Checked docker ($compose + @('up','-d','--no-recreate','--wait','--wait-timeout','1200','keycloak'))
    }
    & $prepareAccounts -Mode Verify
}
if ($preserveRollout) {
    & (Join-Path $PSScriptRoot 'start-preserved-directory.ps1') -ComposeArguments $compose -StatePath $preservedState
} else {
    Invoke-Checked docker ($compose + @('up','-d','--wait','--wait-timeout','1200'))
}
$shieldReady = $false
for ($attempt = 0; $attempt -lt 90; $attempt++) {
    try {
        # This health probe sends no credentials. Browser and service clients validate TLS separately.
        $homepage = Invoke-WebRequest 'https://localhost:8098/' -SkipCertificateCheck -TimeoutSec 3
        if ($homepage.StatusCode -eq 200 -and $homepage.Content -match '<shield-app') {
            $shieldReady = $true
            break
        }
    } catch {
        # A recreated container starts accepting HTTPS after Spring finishes initializing.
    }
    Start-Sleep -Seconds 1
}
if (!$shieldReady) { throw 'The Shield dashboard did not become ready on https://localhost:8098/.' }
$documentReady = $false
for ($attempt = 0; $attempt -lt 60; $attempt++) {
    try {
        $registration = Invoke-RestMethod 'http://localhost:8761/eureka/apps/DOCUMENT-SERVICE' `
            -Headers @{ Accept = 'application/json' } -TimeoutSec 3
        if ($registration.application.instance | Where-Object status -eq 'UP') {
            $documentReady = $true
            break
        }
    } catch {
        # The service can be healthy before discovery sees its first registration.
    }
    Start-Sleep -Seconds 1
}
if (!$documentReady) { throw 'The document service did not register with Enterprise IT discovery.' }
if ($directoryEnabled -and !(Test-Path -LiteralPath $directoryMarker -PathType Leaf)) {
    [IO.File]::WriteAllText($directoryMarker, 'enabled')
}
# Give the gateway one local registry refresh after discovery has the document service.
Start-Sleep -Seconds 6
$python = Join-Path $investigator '.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python)) {
    Invoke-Checked python @('-m','venv',(Join-Path $investigator '.venv'))
    Invoke-Checked $python @('-m','pip','install','-r',(Join-Path $investigator 'requirements.txt'))
}
$env:INVESTIGATOR_AMQP_URL = "amqp://shield:$env:SHIELD_BROKER_PASSWORD@127.0.0.1:5679/%2F"
$pidPath = Join-Path $runtime 'enterprise-shield-worker.pid'
$old = if (Test-Path -LiteralPath $pidPath) {
    $savedId = Get-Content -LiteralPath $pidPath -TotalCount 1
    Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$savedId)" -ErrorAction SilentlyContinue
}
if ($RestartWorker -and $old -and $old.CommandLine -like '*enterprise-shield.sqlite3*worker*') {
    $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($old.ProcessId)" |
        Where-Object { $_.Name -eq 'python.exe' -and $_.CommandLine -like '*enterprise-shield.sqlite3*worker*' }
    foreach ($child in $children) { Stop-Process -Id $child.ProcessId -ErrorAction SilentlyContinue }
    Stop-Process -Id $old.ProcessId -ErrorAction SilentlyContinue
    $old = $null
}
if (!$old -or $old.CommandLine -notlike '*enterprise-shield.sqlite3*worker*') {
    $logStem = Join-Path $runtime ('enterprise-shield-worker-' + [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss'))
    $process = Start-Process -FilePath $python -ArgumentList '-B agent.py --database runtime/enterprise-shield.sqlite3 --provider groq worker' `
        -WorkingDirectory $investigator -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$logStem.out.log" `
        -RedirectStandardError "$logStem.err.log"
    Set-Content -LiteralPath $pidPath -Value $process.Id
    $connected = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if ($process.HasExited) { throw "The agent worker exited. Check $logStem.err.log." }
        if (Select-String -LiteralPath "$logStem.err.log" -SimpleMatch 'worker_connected' -Quiet -ErrorAction SilentlyContinue) {
            $connected = $true
            break
        }
        Start-Sleep -Seconds 1
    }
    if (!$connected) { throw "The agent worker did not confirm RabbitMQ readiness. Check $logStem.err.log." }
    Write-Output "Investigator worker connected. Logs: $logStem.err.log"
}
Write-Output 'Enterprise IT: http://localhost:8080/'
Write-Output 'Shield: https://localhost:8098/'
Write-Output 'Administrator token: SHIELD_ADMIN_TOKEN in shield/.env'
Write-Output 'Enterprise IT application token: SHIELD_APPLICATION_TOKEN in shield/.env'
Write-Output 'Service tokens: the SHIELD_*_TOKEN entries for each service in shield/.env'
