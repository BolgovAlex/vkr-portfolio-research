$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$projectRoot=Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
$raw=Join-Path $projectRoot 'data/first_research_us/fundamental_inputs/raw_sec'
$history=Join-Path $raw 'request_history'
New-Item -ItemType Directory -Path $history -Force | Out-Null
$headers=@{'User-Agent'='VKRPortfolioResearch/0.1 (public academic dataset audit)';Accept='application/json'}
foreach($metaFile in Get-ChildItem -LiteralPath $raw -Recurse -Filter '*.meta.json') {
 $old=Get-Content -LiteralPath $metaFile.FullName -Raw | ConvertFrom-Json
 if ($old.http_status -eq 200 -or -not $old.error) { continue }
 if ($old.error -notmatch 'SSL connection|timed out|connection|temporarily') { continue }
 $attemptFile=Join-Path $history ($old.cik+'_'+$old.kind+'_attempt1.json')
 if (Test-Path -LiteralPath $attemptFile) { continue }
 Copy-Item -LiteralPath $metaFile.FullName -Destination $attemptFile
 Start-Sleep -Seconds 1
 $result=[ordered]@{cik=$old.cik;tickers=$old.tickers;kind=$old.kind;url=$old.url;target=$old.target;started_at_utc=[datetime]::UtcNow.ToString('o');retry_number=1;previous_attempt_file=$attemptFile}
 try {
  $response=Invoke-WebRequest -Uri $old.url -Headers $headers -OutFile $old.target -PassThru -SkipHttpErrorCheck -TimeoutSec 45
  $result['http_status']=[int]$response.StatusCode
  $result['bytes']=(Get-Item -LiteralPath $old.target).Length
  $result['sha256']=(Get-FileHash -LiteralPath $old.target -Algorithm SHA256).Hash.ToLowerInvariant()
  $result['content_type']=@($response.Headers['Content-Type'])
  $result['downloaded']=$response.StatusCode -eq 200
 } catch {
  $result['error']=$_.Exception.Message
  $result['downloaded']=$false
 }
 $result['ended_at_utc']=[datetime]::UtcNow.ToString('o')
 $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $metaFile.FullName -Encoding utf8
 Write-Output ([ordered]@{kind=$old.kind;cik=$old.cik;status=$result['http_status'];error=$result['error']} | ConvertTo-Json -Compress)
 if ($result['http_status'] -in 403,429) { break }
}
