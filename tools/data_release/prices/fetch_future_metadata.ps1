$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$projectRoot=(Get-Item -LiteralPath (Join-Path $PSScriptRoot '../../..')).FullName
$out=Join-Path $projectRoot 'data/release_v1/prices'
$cache=Join-Path $out 'raw'
New-Item -ItemType Directory -Path $cache -Force | Out-Null
$queue=Import-Csv -LiteralPath (Join-Path $out 'request_queue_future.csv')
$shared=[hashtable]::Synchronized(@{Stop=$false})
$records=@($queue | ForEach-Object -Parallel {
    $state=$using:shared
    $destination=Join-Path $using:cache ($_.request_id+'.json')
    $url='https://query1.finance.yahoo.com/v8/finance/chart/'+[uri]::EscapeDataString($_.provider_symbol)+'?period1='+$_.period1+'&period2='+$_.period2+'&interval='+$_.interval+'&events=div%2Csplits&includeAdjustedClose=true'
    $record=[ordered]@{request_id=$_.request_id;ticker=$_.ticker;provider_symbol=$_.provider_symbol;kind=$_.kind;url=$url;downloaded_at_utc=[DateTime]::UtcNow.ToString('o');status='pending';http_status=$null;file=$destination;error=$null}
    if($state.Stop){$record.status='skipped_after_rate_limit'}
    elseif(Test-Path -LiteralPath $destination){$record.status='cached';$record.http_status=200}
    else {
        try{$r=Invoke-WebRequest -Uri $url -Headers @{'User-Agent'='Mozilla/5.0 VKR research data preparation'} -OutFile $destination -PassThru -TimeoutSec 20;$record.http_status=[int]$r.StatusCode;$record.status='downloaded'}
        catch{$record.status='failed';$record.error=$_.Exception.Message;if($_.Exception.Response){$record.http_status=[int]$_.Exception.Response.StatusCode};if($record.http_status -eq 429){$state.Stop=$true}}
    }
    if(Test-Path -LiteralPath $destination){$record.bytes=(Get-Item -LiteralPath $destination).Length;$record.sha256=(Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()}
    $record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $using:cache ($_.request_id+'.request.json')) -Encoding utf8
    Start-Sleep -Milliseconds 500
    [pscustomobject]$record
} -ThrottleLimit 2)
$records | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $out 'download_manifest_future.json') -Encoding utf8
$records | Group-Object status | Select-Object Name,Count | ConvertTo-Json
