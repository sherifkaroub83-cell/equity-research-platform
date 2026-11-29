# Rebuild START-HERE.html from the stored data
function Build-Dashboard([scriptblock]$log) {
    $data = ND
    $data['generatedAt'] = NowIso
    $status = SLoadD 'status.json'; $data['status'] = $status
    $issuers = ND
    $idir = DPath 'issuers'
    if ([IO.Directory]::Exists($idir)) {
        foreach ($f in [IO.Directory]::GetFiles($idir, '*.json')) {
            try { $d = JP ([IO.File]::ReadAllText($f, [Text.Encoding]::UTF8)); if ($d) { $issuers[(GS $d 'issuerId')] = $d } } catch { if ($log) { & $log ('skip ' + $f + ': ' + $_.Exception.Message) } }
        }
    }
    $venues = NL; $listings = ND
    foreach ($v in $script:Venues) {
        $doc = SLoadD ('listings/' + $v.Id + '.json')
        $rows = NL; $located = 0; $extracted = 0; $seen = @{}; $active = 0
        foreach ($r in (ToList (G $doc 'records'))) {
            $iid = GS $r 'issuerId'; $miss = GS $r 'missingSince'
            if (-not $miss) { $active++ }
            $rows.Add([object[]]@((GS $r 'ticker'), (GS $r 'name'), (GS $r 'nameAr'), (GS $r 'sector'), (GS $r 'secType'), $iid, (GS $r 'isin'), $miss, (GS $r 'key'), (GS $r 'securityName')))
            if ($iid -and -not $seen.ContainsKey($iid) -and $issuers.ContainsKey($iid)) {
                $seen[$iid] = $true; $iss = $issuers[$iid]
                if ((ToList (G $iss 'facts')).Count -gt 0) { $extracted++ }
                if ((ToList (G $iss 'filings')).Count -gt 0) { $located++ }
            }
        }
        $listings[$v.Id] = $rows
        switch ($v.Country) { 'US' { if ($v.Id -eq 'US-NASDAQ') { $sk = 'nasdaqtrader:nasdaqlisted' } else { $sk = 'nasdaqtrader:otherlisted' } } 'SA' { $sk = 'tadawul:search' } 'AE' { if ($v.Id -eq 'AE-ADX') { $sk = $null } else { $sk = 'dfm:FreshSecuritiesLists' } } default { $sk = 'egx:listedstocks' } }
        $stt = $null; if ($sk -and $status.ContainsKey($sk)) { $stt = $status[$sk] }
        $cov = G $doc 'coverage'; if ($null -eq $cov) { $cov = O @('status', 'not yet checked') }
        $venues.Add((O @('id', $v.Id, 'country', $v.Country, 'name', $v.Name, 'short', $v.Short, 'source', (G $doc 'source'), 'coverage', $cov, 'counts', (G $doc 'counts'),
                    'retrievedAt', (GS $doc 'retrievedAt'), 'sourceTimestamp', (GS $doc 'sourceTimestamp'), 'warning', (GS $doc 'warning'), 'status', $stt,
                    'issuersWithReports', $located, 'issuersWithFigures', $extracted, 'listings', $active)))
    }
    $data['venues'] = $venues; $data['listings'] = $listings; $data['issuers'] = $issuers
    $runs = NL
    $rp = DPath 'runs.jsonl'
    if ([IO.File]::Exists($rp)) {
        $all = [IO.File]::ReadAllLines($rp, [Text.Encoding]::UTF8)
        for ($i = $all.Length - 1; $i -ge 0 -and $runs.Count -lt 60; $i--) { if ($all[$i].Trim()) { try { $runs.Add((JP $all[$i])) } catch { } } }
    }
    $data['runs'] = $runs
    $data['tracked'] = ToList (G (Cfg 'tracked.json') 'issuers')
    $data['registered'] = Cfg 'issuer-sources.json'
    $snap = SLoad 'snapshot/stc-mobily.json'
    $tpl = [IO.File]::ReadAllText((Join-Path (Join-Path $script:Root 'engine') 'dashboard.template.html'), [Text.Encoding]::UTF8)
    $snapJson = 'null'; if ($snap) { $snapJson = JW $snap }
    $html = $tpl.Replace('/*__DATA__*/null', (JW $data)).Replace('/*__SNAP__*/null', $snapJson)
    $dash = Join-Path (Join-Path $script:Root 'data') 'dashboard'; [IO.Directory]::CreateDirectory($dash) | Out-Null
    WriteAtomic (Join-Path $dash 'START-HERE.html') $html
    if ($log) { & $log ('Dashboard rebuilt: data\dashboard\START-HERE.html (' + [int]($html.Length / 1024) + ' KB)') }
}
