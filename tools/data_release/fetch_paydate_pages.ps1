$ErrorActionPreference='Stop'
$queue=Import-Csv -LiteralPath data/release_v1/dividends/request_queue.csv
$stopHosts=[System.Collections.Concurrent.ConcurrentDictionary[string,bool]]::new()
$queue | ForEach-Object -ThrottleLimit 2 -Parallel {
    $item=$_
    $stop=$using:stopHosts
    if($stop.ContainsKey($item.site)){return}
    $path=$item.raw_file
    if(Test-Path -LiteralPath $path){return}
    $result=[ordered]@{symbol=$item.symbol;source_symbol=$item.source_symbol;site=$item.site;url=$item.url;attempted_at=[DateTime]::UtcNow.ToString('o');status='pending';http_status=$null}
    for($attempt=1;$attempt -le 2;$attempt++){
        try{
            $r=Invoke-WebRequest -Uri $item.url -Headers @{'User-Agent'='Mozilla/5.0';Accept='text/html'} -TimeoutSec 25
            [IO.File]::WriteAllText($path,$r.Content)
            $result.status='downloaded';$result.http_status=[int]$r.StatusCode
            $result.sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
            $result.bytes=(Get-Item -LiteralPath $path).Length
            break
        }catch{
            $status=$null
            if($_.Exception.Response){$status=[int]$_.Exception.Response.StatusCode}
            $result.status='failed';$result.http_status=$status;$result.error=$_.Exception.Message
            if($status -in @(401,403,429)){$stop.TryAdd($item.site,$true)|Out-Null;break}
            if($attempt -eq 1){Start-Sleep -Milliseconds 1000}
        }
    }
    [IO.File]::WriteAllText(($path+'.metadata.json'),($result|ConvertTo-Json -Depth 5))
    Start-Sleep -Milliseconds 700
}
Write-Output ('collection_complete stopped_hosts='+($stop.Keys -join ','))
