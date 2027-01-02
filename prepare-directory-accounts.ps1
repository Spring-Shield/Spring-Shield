[CmdletBinding()]
param([ValidateSet('Plan', 'PrepareImport', 'PrepareStartup', 'Apply', 'Verify')] [string]$Mode = 'Plan')

$ErrorActionPreference = 'Stop'
$keycloak = 'http://localhost:8180'
$realm = 'enterprise-it'
$audience = 'enterprise-it-directory'
$clients = [ordered]@{
    'api-gateway' = @('activity')
    'document-service' = @('activity', 'company', 'employee')
    'it-support-service' = @('activity', 'employee', 'technician', 'reporter')
    'equipment-service' = @('activity', 'company', 'employee')
    'software-access-service' = @('activity', 'employee')
    'finance-service' = @('activity')
    'notification-service' = @('activity', 'employee')
    'supplier-service' = @('activity', 'company')
    'purchasing-service' = @('activity', 'employee')
    'audit-service' = @('activity', 'employee')
}
$importPath = Join-Path $PSScriptRoot 'shield/data/directory/accounts-import.json'

if ($Mode -eq 'Plan') {
    foreach ($entry in $clients.GetEnumerator()) {
        Write-Output ('shield-directory-{0}: {1}' -f $entry.Key, ($entry.Value -join ', '))
    }
    return
}
if ($Mode -eq 'Apply' -and !$env:KEYCLOAK_DIRECTORY_ADMIN_TOKEN) {
    throw 'Supply an existing Keycloak client administrator access token in KEYCLOAK_DIRECTORY_ADMIN_TOKEN in this process.'
}

if (!(Test-Path -LiteralPath $importPath)) {
    if ($Mode -eq 'Verify') { throw 'Prepare and import the service accounts before verifying.' }
    $configurations = foreach ($service in $clients.Keys) {
        [ordered]@{
            clientId = "shield-directory-$service"
            enabled = $true
            protocol = 'openid-connect'
            clientAuthenticatorType = 'client-secret'
            secret = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32)).ToLowerInvariant()
            publicClient = $false
            bearerOnly = $false
            serviceAccountsEnabled = $true
            standardFlowEnabled = $false
            directAccessGrantsEnabled = $false
            implicitFlowEnabled = $false
            fullScopeAllowed = $false
            attributes = @{ 'access.token.lifespan' = '120' }
            protocolMappers = @(
                @{
                    name = 'Company directory audience'
                    protocol = 'openid-connect'
                    protocolMapper = 'oidc-audience-mapper'
                    config = @{
                        'included.custom.audience' = $audience
                        'access.token.claim' = 'true'
                        'id.token.claim' = 'false'
                    }
                }
                @{
                    name = 'Company directory read permissions'
                    protocol = 'openid-connect'
                    protocolMapper = 'oidc-hardcoded-claim-mapper'
                    config = @{
                        'claim.name' = 'directory_reads'
                        'claim.value' = $clients[$service] -join ' '
                        'jsonType.label' = 'String'
                        'access.token.claim' = 'true'
                        'id.token.claim' = 'false'
                    }
                }
            )
        }
    }
    $document = @{ ifResourceExists = 'SKIP'; clients = @($configurations) } | ConvertTo-Json -Depth 10
    New-Item -ItemType Directory -Path (Split-Path -Parent $importPath) -Force | Out-Null
    [IO.File]::WriteAllText($importPath, $document + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
}

if ($Mode -eq 'PrepareImport') {
    Write-Output "Private Keycloak import: $importPath"
    return
}

$text = [IO.File]::ReadAllText($importPath)
$document = $text | ConvertFrom-Json
$expectedIds = @($clients.Keys | ForEach-Object { "shield-directory-$_" })
if ((Compare-Object @('clients', 'ifResourceExists') ($document.PSObject.Properties.Name | Sort-Object)) -or
    $document.ifResourceExists -ne 'SKIP' -or
    (Compare-Object ($expectedIds | Sort-Object) ($document.clients.clientId | Sort-Object))) {
    throw 'Prepared import has unexpected service accounts or an overwrite policy.'
}
if ($Mode -eq 'PrepareStartup') {
    $seedPath = Join-Path $PSScriptRoot 'enterprise-it-platform/infrastructure/keycloak/enterprise-it-realm.json'
    $seed = [IO.File]::ReadAllText($seedPath) | ConvertFrom-Json -AsHashtable
    $usernames = @($expectedIds | ForEach-Object { "service-account-$_" })
    if ($seed.realm -cne $realm -or
            ($seed.clients | Where-Object { $_.clientId -in $expectedIds }) -or
            ($seed.users | Where-Object { $_.username -in $usernames -or $_.serviceAccountClientId -in $expectedIds })) {
        throw 'The base Enterprise IT realm does not match the directory bootstrap.'
    }
    foreach ($provider in $seed.components.'org.keycloak.userprofile.UserProfileProvider') {
        $config = $provider.config
        if (!$config.'kc.user.profile.config') { continue }
        $config.'kc.user.profile.config' = @(foreach ($entry in $config.'kc.user.profile.config') {
            $profile = $entry | ConvertFrom-Json -AsHashtable
            if ($profile.unmanagedAttributePolicy -ceq 'DISABLED') {
                # Keycloak 26.8.2 represents disabled unmanaged attributes by omitting the policy.
                $profile.Remove('unmanagedAttributePolicy')
                $profile | ConvertTo-Json -Depth 100 -Compress
            } else {
                $entry
            }
        })
    }
    $seed.clients = @($seed.clients) + @($document.clients)
    $seed.users = @($seed.users) + @(foreach ($id in $expectedIds) {
        @{
            username = "service-account-$id"
            enabled = $true
            serviceAccountClientId = $id
        }
    })
    $startupPath = Join-Path (Split-Path -Parent $importPath) 'enterprise-it-realm.json'
    $json = $seed | ConvertTo-Json -Depth 100
    [IO.File]::WriteAllText($startupPath, $json + [Environment]::NewLine, [Text.UTF8Encoding]::new($false))
    Write-Output "Prepared Keycloak startup realm with $($expectedIds.Count) directory service accounts."
    return
}
if ($Mode -eq 'Apply') {
    $request = @{
        Method = 'Post'
        Uri = "$keycloak/admin/realms/$realm/partialImport"
        ContentType = 'application/json'
        Headers = @{ Authorization = "Bearer $env:KEYCLOAK_DIRECTORY_ADMIN_TOKEN" }
        Body = $text
        TimeoutSec = 20
        MaximumRedirection = 0
    }
    try {
        $receipt = Invoke-RestMethod @request
    } catch {
        throw 'Keycloak refused the scoped service account import. Confirm the supplied administration token can create clients in the Enterprise IT realm.'
    }
    if ($receipt.overwritten -ne 0 -or $receipt.added + $receipt.skipped -ne $expectedIds.Count) {
        throw 'Unexpected Skip import receipt.'
    }
    foreach ($added in @($receipt.results | Where-Object { $_.action -ceq 'ADDED' })) {
        if ($added.resourceType -cne 'CLIENT' -or $added.resourceName -cnotin $expectedIds -or
                $added.id -notmatch '^[a-f0-9-]{36}$') { throw 'Unexpected newly imported Keycloak resource.' }
        # Keycloak 26.8.2 can import serviceAccountsEnabled before it creates the backing user.
        $account = Invoke-RestMethod -Uri "$keycloak/admin/realms/$realm/clients/$($added.id)/service-account-user" -Headers $request.Headers -MaximumRedirection 0 -TimeoutSec 20
        if (!$account.enabled -or $account.username -cne "service-account-$($added.resourceName)") {
            throw "Missing backing service account for $($added.resourceName)."
        }
    }
}
foreach ($client in $document.clients) {
    $tokenStatus = $null
    try {
        $response = Invoke-RestMethod -Method Post -Uri "$keycloak/realms/$realm/protocol/openid-connect/token" -ContentType 'application/x-www-form-urlencoded' -MaximumRedirection 0 -SkipHttpErrorCheck -StatusCodeVariable tokenStatus -Body @{
            grant_type = 'client_credentials'
            client_id = $client.clientId
            client_secret = $client.secret
        } -TimeoutSec 12
        if ($tokenStatus -ne 200) { throw "Keycloak token request HTTP $tokenStatus" }
        $claimsData = ($response.access_token -split '\.')[1].Replace('-', '+').Replace('_', '/')
        $claimsData += '=' * ((4 - $claimsData.Length % 4) % 4)
        $claims = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($claimsData)) | ConvertFrom-Json
        $service = $client.clientId.Substring('shield-directory-'.Length)
        $expectedReads = $clients[$service] -join ' '
        if ($claims.directory_reads -cne $expectedReads -or $claims.iss -ne "$keycloak/realms/$realm" -or
            $claims.azp -ne $client.clientId -or $audience -notin @($claims.aud) -or
            'enterprise-it-gateway' -in @($claims.aud) -or $claims.employee_id -or
            $response.expires_in -lt 1 -or $response.expires_in -gt 120) {
            throw 'Unexpected token audience, caller, permissions, or lifetime.'
        }
    } catch {
        $reason = if ($tokenStatus -and $tokenStatus -ne 200) { "HTTP $tokenStatus" } else { 'request or claim validation failed' }
        throw "Could not verify the expected directory token for $($client.clientId) ($reason). No credentials were printed."
    }
    Write-Output "$($client.clientId): issuer, caller, audience, read permissions and lifetime matched"
}
