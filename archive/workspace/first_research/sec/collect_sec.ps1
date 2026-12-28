param([int]$Workers=2)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$queue=Import-Csv -LiteralPath (Join-Path $PSScriptRoot 'sec_request_queue.csv')
$headers=@{'User-Agent'='VKRPortfolioResearch/0.1 (public academic dataset audit)';Accept='application/json'}
$stopState=[System.Collections.Concurrent.ConcurrentDictionary[string,bool]]::new()
$stopState['stop']=$false
$queue | ForEach-Object -Parallel {
 $item=$_
 $ProgressPreference='SilentlyContinue'
 $headers=$using:headers
 $stopState=$using:stopState
 if (Test-Path -LiteralPath $item.meta) {
  try {
   $existing=Get-Content -LiteralPath $item.meta -Raw | ConvertFrom-Json
   if ($existing.http_status -eq 200 -and (Test-Path -LiteralPath $item.target)) { return }
  } catch {}
 }
 if ($stopState['stop']) { return }
 $result=[ordered]@{cik=$item.cik;tickers=$item.tickers;kind=$item.kind;url=$item.url;target=$item.target;started_at_utc=[datetime]::UtcNow.ToString('o')}
 try {
  $response=Invoke-WebRequest -Uri $item.url -Headers $headers -OutFile $item.target -PassThru -SkipHttpErrorCheck -TimeoutSec 45
  $result['http_status']=[int]$response.StatusCode
  $result['bytes']=(Get-Item -LiteralPath $item.target).Length
  $result['sha256']=(Get-FileHash -LiteralPath $item.target -Algorithm SHA256).Hash.ToLowerInvariant()
  $result['content_type']=@($response.Headers['Content-Type'])
  $result['downloaded']=$response.StatusCode -eq 200
  if ($response.StatusCode -in 403,429) { $stopState['stop']=$true }
 } catch {
  $result['error']=$_.Exception.Message
  $result['downloaded']=$false
 } finally {
  $result['ended_at_utc']=[datetime]::UtcNow.ToString('o')
  $result | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $item.meta -Encoding utf8
  Write-Output ([ordered]@{kind=$item.kind;cik=$item.cik;status=$result['http_status'];bytes=$result['bytes'];error=$result['error']} | ConvertTo-Json -Compress)
  Start-Sleep -Milliseconds 750
 }
} -ThrottleLimit $Workers
