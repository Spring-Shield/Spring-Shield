[CmdletBinding()]
param([switch]$Once)
$ErrorActionPreference = 'Stop'
$receipt = Join-Path $PSScriptRoot 'shield/data/directory/preserved-rollout.json'
$directory = Join-Path $PSScriptRoot 'shield/data/live'
$statusFile = Join-Path $directory 'service-lifecycle.json'
$staging = Join-Path $directory 'service-lifecycle.pending.json'
$names = 'document-service','company-employee-service','it-support-service','equipment-service',
    'software-access-service','finance-service','notification-service','supplier-service','purchasing-service','audit-service'

try {
    $lock = [IO.File]::Open((Join-Path $directory 'service-lifecycle.lock'),'OpenOrCreate','ReadWrite','None')
} catch [IO.IOException] {
    return
}
try {
    do {
        try {
            $current = if (Test-Path -LiteralPath $receipt) {
                Get-Content -LiteralPath $receipt -Raw | ConvertFrom-Json -AsHashtable
            }
            $containerNames = [ordered]@{}
            foreach ($name in $names) {
                $containerName = if ($current) { $current.containers[$name] } else { "enterprise-it-platform-$name-1" }
                if ($containerName -and $containerName -match ('^enterprise-it-(platform|directory-[a-f0-9]{10})-' + $name + '-1$')) {
                    $containerNames[$containerName] = $name
                }
            }
            $targetNames = @($containerNames.Keys)
            $rows = if ($targetNames) {
                docker inspect --format '{{.Name}}|{{json .State}}' @targetNames 2>$null
            }
            $reported = [ordered]@{}
            foreach ($row in $rows) {
                $container,$raw = $row -split '\|',2
                $service = $containerNames[$container.TrimStart('/')]
                if (!$service) { continue }
                $dockerState = $raw | ConvertFrom-Json
                if ($dockerState.Running -and !$dockerState.Restarting) { continue }
                $finished = [DateTimeOffset]::MinValue
                if (![DateTimeOffset]::TryParse($dockerState.FinishedAt,[ref]$finished) -or $finished.Year -lt 2000) { continue }
                $code = [int]$dockerState.ExitCode
                $oom = [bool]$dockerState.OOMKilled
                # Signal exits alone cannot distinguish an operator stop from a failure.
                $crash = $oom -or ($code -gt 0 -and $code -lt 128)
                $reported[$service] = @{
                    state = if ($crash) { 'crashed' } else { 'stopped' }
                    reason = if ($oom) { 'out-of-memory' } elseif ($crash) { 'abnormal-exit' } else { 'stopped' }
                    finishedAt = $finished.ToUnixTimeMilliseconds()
                }
            }
            $snapshot = @{observedAt=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds();services=$reported}
            [IO.File]::WriteAllText($staging,($snapshot | ConvertTo-Json -Depth 5 -Compress))
            [IO.File]::Move($staging,$statusFile,$true)
        } catch {
            if ($Once) { throw }
            Write-Warning 'Lifecycle observation could not be updated.'
        }
        if (!$Once) { Start-Sleep -Seconds 6 }
    } while (!$Once)
} finally {
    $lock.Dispose()
}
