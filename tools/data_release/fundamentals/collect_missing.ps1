# Collect every admitted issuer without changing an existing snapshot.
$ErrorActionPreference = 'Stop'
$fundRoot = (Resolve-Path (Join-Path $PSScriptRoot '../../..')).Path
$fundRaw = Join-Path $fundRoot 'data/release_v1/fundamentals/raw_sec'
$fundSources = @('data/first_research_us/fundamental_inputs/raw_sec/companyfacts', 'data/iterations/fundamentals_20261117/predecessor_raw', 'data/release_v1/fundamentals/raw_sec')
$fundExisting = @{}
foreach ($fundFolder in $fundSources) {
 foreach ($fundFile in Get-ChildItem -LiteralPath (Join-Path $fundRoot $fundFolder) -Filter 'CIK*.json') {
  if ($fundFile.BaseName -match '^CIK([0-9]{10})$') { $fundExisting[$Matches[1]] = $true }
 }
}
$fundLinks = Import-Csv -LiteralPath (Join-Path $fundRoot 'data/release_v1/identity/issuer_links.csv')
$fundCiks = $fundLinks | Where-Object identity_admitted -eq 'True' | Select-Object -ExpandProperty issuer_cik -Unique
foreach ($fundCik in $fundCiks) {
 if ($fundExisting.ContainsKey($fundCik)) { continue }
 $fundUrl = "https://data.sec.gov/api/xbrl/companyfacts/CIK$fundCik.json"
 $fundPath = Join-Path $fundRaw "CIK$fundCik.json"
 try {
  Invoke-WebRequest -Uri $fundUrl -UserAgent 'VKRPortfolioResearch/0.1 (public academic dataset audit)' -OutFile $fundPath
  @{url=$fundUrl;retrieved_at=[DateTime]::UtcNow.ToString('o');http_status=200;bytes=(Get-Item -LiteralPath $fundPath).Length;sha256=(Get-FileHash -LiteralPath $fundPath -Algorithm SHA256).Hash.ToLower()} | ConvertTo-Json | Set-Content -LiteralPath ([IO.Path]::ChangeExtension($fundPath,'.meta.json')) -Encoding utf8
 } catch { $_.Exception.Message | Set-Content -LiteralPath ($fundPath+'.error.txt') }
 Start-Sleep -Milliseconds 1100
}
