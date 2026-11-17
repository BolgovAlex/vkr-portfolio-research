$ErrorActionPreference='Stop';$ProgressPreference='SilentlyContinue'
$projectRoot=(Get-Item -LiteralPath (Join-Path $PSScriptRoot '../../..')).FullName
$out=Join-Path $projectRoot 'data/release_v1/prices'
$cache=Join-Path $out 'raw'
$queue=Import-Csv -LiteralPath (Join-Path $out 'request_queue_future.csv')
$shared=[hashtable]::Synchronized(@{Stop=$false})
$records=@($queue | ForEach-Object -Parallel {
    $state=$using:shared
    $destination=Join-Path $using:cache ('nasdaq_div_'+$_.ticker+'.json')
    $url='https://api.nasdaq.com/api/quote/'+[uri]::EscapeDataString($_.provider_symbol)+'/dividends?assetclass=stocks&limit=5000'
    $record=[ordered]@{ticker=$_.ticker;provider_symbol=$_.provider_symbol;url=$url;downloaded_at_utc=[DateTime]::UtcNow.ToString('o');status='pending';http_status=$null;file=$destination;error=$null}
    if($state.Stop){$record.status='skipped_after_rate_limit'}
    elseif(Test-Path -LiteralPath $destination){$record.status='cached';$record.http_status=200}
    else{try{$r=Invoke-WebRequest -Uri $url -Headers @{'User-Agent'='Mozilla/5.0'} -OutFile $destination -PassThru -TimeoutSec 20;$record.http_status=[int]$r.StatusCode;$record.status='downloaded'}catch{$record.status='failed';$record.error=$_.Exception.Message;if($_.Exception.Response){$record.http_status=[int]$_.Exception.Response.StatusCode};if($record.http_status -eq 429){$state.Stop=$true}}}
    if(Test-Path -LiteralPath $destination){$record.bytes=(Get-Item -LiteralPath $destination).Length;$record.sha256=(Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()}
    $record | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $using:cache ('nasdaq_div_'+$_.ticker+'.request.json')) -Encoding utf8
    Start-Sleep -Milliseconds 500
    [pscustomobject]$record
} -ThrottleLimit 2)
$records | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $out 'download_manifest_dividends.json') -Encoding utf8
$records | Group-Object status | Select-Object Name,Count | ConvertTo-Json
