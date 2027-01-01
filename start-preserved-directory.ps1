[CmdletBinding()]
param(
    [Parameter(Mandatory)][string[]]$ComposeArguments,
    [Parameter(Mandatory)][string]$StatePath
)

$ErrorActionPreference = 'Stop'
$services = @('shield-host','company-employee-service','document-service','it-support-service',
    'equipment-service','software-access-service','finance-service','notification-service',
    'supplier-service','purchasing-service','audit-service','api-gateway')
$resolved = docker @ComposeArguments config --format json
if ($LASTEXITCODE) { throw 'Could not resolve the Enterprise IT deployment.' }
$configuration = ($resolved -join "`n") | ConvertFrom-Json -AsHashtable
$network = $configuration.networks.default.name
if ($configuration.name -ne 'enterprise-it-platform' -or $network -ne 'enterprise-it-platform_default') {
    throw 'The preserved rollout requires the existing Enterprise IT project network.'
}
$null = docker network inspect $network
if ($LASTEXITCODE) { throw 'The Enterprise IT network is unavailable.' }

function Set-RolloutContainers([string]$Action, [string[]]$Names) {
    $state = @(docker inspect --format '{{.State.Running}}' @Names)
    if ($LASTEXITCODE -or $state.Count -ne $Names.Count) { throw 'Could not inspect the preserved containers.' }
    $selected = @(for ($index = 0; $index -lt $Names.Count; $index++) {
        if (($Action -eq 'start') -ne ($state[$index] -eq 'true')) { $Names[$index] }
    })
    if ($selected) {
        docker $Action @selected
        if ($LASTEXITCODE) { throw "Docker could not $Action the selected services." }
    }
}

function Wait-DirectoryContainers([string[]]$Names) {
    $timer = [Diagnostics.Stopwatch]::StartNew()
    while ($timer.Elapsed.TotalSeconds -lt 1200) {
        $status = @(docker inspect --format '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' @Names)
        if ($LASTEXITCODE -or ($status | Where-Object { $_ -match ' (exited|dead)( |$)' })) {
            throw ('A directory rollout container exited. ' + ($status -join ', '))
        }
        if (!($status | Where-Object { $_ -notmatch ' running(?: healthy)?\s*$' })) { return }
        Start-Sleep -Seconds 4
    }
    throw ('Directory rollout health checks timed out. ' + ($status -join ', '))
}

function Start-DirectoryContainers([System.Collections.IDictionary]$Names) {
    Set-RolloutContainers start @($Names['shield-host'])
    $applications = @($services | Where-Object { $_ -notin @('shield-host','api-gateway') } | ForEach-Object { $Names[$_] })
    Set-RolloutContainers start $applications
    Wait-DirectoryContainers $applications
    Set-RolloutContainers start @($Names['api-gateway'])
    Wait-DirectoryContainers @($Names['api-gateway'])
}

$desired = [ordered]@{ services = [ordered]@{}; networks = @{default = @{external = $true; name = $network}} }
foreach ($service in $services) {
    $definition = $configuration.services[$service]
    if (!$definition.image -or $definition.build -or $definition.network_mode -or
            ($definition.networks.Keys | Where-Object { $_ -ne 'default' }) -or
            ($definition.volumes | Where-Object { $_.type -ne 'bind' })) {
        throw "The protected service $service must have an existing image, the project network and bind mounts only."
    }
    foreach ($key in @('depends_on','container_name','build')) { $definition.Remove($key) }
    $definition.networks = @{default = @{aliases = @($service)}}
    $definition.pull_policy = 'never'
    $desired.services[$service] = $definition
}

$serialized = $desired | ConvertTo-Json -Depth 32 -Compress
$fingerprint = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::UTF8.GetBytes($serialized)))
$prior = if (Test-Path -LiteralPath $StatePath -PathType Leaf) {
    [IO.File]::ReadAllText($StatePath) | ConvertFrom-Json -AsHashtable
}
if ($prior -and $prior.fingerprint -eq $fingerprint) {
    Start-DirectoryContainers $prior.containers
    Write-Output "Reused protected containers from $($prior.project)."
    return
}

$previous = [ordered]@{}
$replacement = [ordered]@{}
$project = 'enterprise-it-directory-' + [Guid]::NewGuid().ToString('N').Substring(0,10)
foreach ($service in $services) {
    $previous[$service] = if ($prior) { $prior.containers[$service] } else { "enterprise-it-platform-$service-1" }
    if (!$previous[$service]) { throw "Could not locate the existing $service container." }
    $replacement[$service] = "$project-$service-1"
    $desired.services[$service].container_name = $replacement[$service]
}
$originalIds = @(docker inspect --format '{{.Id}}' @($previous.Values))
if ($LASTEXITCODE -or $originalIds.Count -ne $services.Count) { throw 'The original service set is incomplete.' }

# The resolved configuration and its credentials stay in memory and go directly to Docker.
$document = $desired | ConvertTo-Json -Depth 32 -Compress
$document | docker compose --project-directory $PSScriptRoot -f - -p $project create --no-build --no-recreate
if ($LASTEXITCODE) { throw 'Could not stage the protected containers. The original services were not stopped.' }

$restore = $true
try {
    Set-RolloutContainers stop @($previous.Values)
    Start-DirectoryContainers $replacement
    $receipt = @{project=$project; fingerprint=$fingerprint; containers=$replacement; retained=$previous}
    [IO.File]::WriteAllText($StatePath, ($receipt | ConvertTo-Json -Depth 6), [Text.UTF8Encoding]::new($false))
    $restore = $false
} finally {
    if ($restore) {
        Write-Output 'Restoring the original application containers after the unsuccessful cutover.'
        Set-RolloutContainers stop @($replacement.Values)
        Start-DirectoryContainers $previous
    }
}
$retainedIds = @(docker inspect --format '{{.Id}}' @($previous.Values))
if ($LASTEXITCODE -or (Compare-Object $originalIds $retainedIds)) { throw 'The original containers could not all be verified by ID.' }
Write-Output "Started $($services.Count) protected application containers and retained all $($retainedIds.Count) originals."
