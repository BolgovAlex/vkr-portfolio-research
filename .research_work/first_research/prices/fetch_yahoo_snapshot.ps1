$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$scriptRoot=$PSScriptRoot
$projectRoot=(Get-Item -LiteralPath (Join-Path $scriptRoot '../../..')).FullName
$roster=Import-Csv -LiteralPath (Join-Path $projectRoot 'data/first_research_us/price_inputs/universe_20211231.csv')
$cache=Join-Path $scriptRoot 'cache/yahoo'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
$shared=[hashtable]::Synchronized(@{Stop=$false})
$records=@($roster | ForEach-Object -Parallel {
    $symbol=$_.ticker
    $providerSymbol=switch ($symbol) {'BF.B' {'BF-B'} 'BRK.B' {'BRK-B'} default {$symbol}}
    $url='https://query1.finance.yahoo.com/v8/finance/chart/'+[uri]::EscapeDataString($providerSymbol)+'?period1=1167609600&period2=1640995200&interval=1d&events=div%2Csplits'
    $destination=Join-Path $using:cache ($symbol+'.json')
    $record=[ordered]@{ticker=$symbol;provider_symbol=$providerSymbol;url=$url;period_start='2007-01-01';period_end_exclusive='2022-01-01';downloaded_at_utc=[DateTime]::UtcNow.ToString('o');status='pending';http_status=$null;file=$destination;error=$null}
    $state=$using:shared
    if ($state.Stop) {$record.status='skipped_after_rate_limit'}
    elseif (Test-Path -LiteralPath $destination) {
        try {
            $cached=Get-Content -LiteralPath $destination -Raw | ConvertFrom-Json
            if ($cached.chart.result.Count -eq 1 -and -not $cached.chart.error) {
                $record.status='cached_initial_probe_or_previous_identical_request'
                $record.http_status=200
            } else {throw 'cached response is not a successful single-series chart'}
        } catch {$record.status='bad_cached_response';$record.error=$_.Exception.Message}
    } else {
        try {
            $response=Invoke-WebRequest -Uri $url -Headers @{'User-Agent'='Mozilla/5.0 VKR research data audit'} -OutFile $destination -PassThru -TimeoutSec 20
            $record.http_status=[int]$response.StatusCode
            $record.status='downloaded'
        } catch {
            $record.status='failed'
            $record.error=$_.Exception.Message
            if ($_.Exception.Response) {$record.http_status=[int]$_.Exception.Response.StatusCode}
            if ($record.http_status -eq 429) {$state.Stop=$true}
        }
    }
    if (($record.status -eq 'downloaded') -or ($record.status -like 'cached*')) {
        $record.bytes=(Get-Item -LiteralPath $destination).Length
        $record.sha256=(Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $using:cache ($symbol+'.request.json')) -Encoding utf8
    Start-Sleep -Milliseconds 350
    [pscustomobject]$record
} -ThrottleLimit 2)
$records | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $scriptRoot 'cache/yahoo_requests.json') -Encoding utf8
$records | Group-Object status | Select-Object Name,Count | ConvertTo-Json
