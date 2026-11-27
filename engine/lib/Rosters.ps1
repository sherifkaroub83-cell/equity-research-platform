# Market directory (listing roster) adapters
$script:Venues = @(
    @{ Id = 'EG-EGX'; Country = 'EG'; Name = 'Egyptian Exchange (EGX)'; Short = 'EGX' },
    @{ Id = 'SA-MAIN'; Country = 'SA'; Name = 'Saudi Exchange - Main Market'; Short = 'Main Market' },
    @{ Id = 'SA-NOMU'; Country = 'SA'; Name = 'Saudi Exchange - Nomu (Parallel Market)'; Short = 'Nomu' },
    @{ Id = 'AE-ADX'; Country = 'AE'; Name = 'Abu Dhabi Securities Exchange (ADX)'; Short = 'ADX' },
    @{ Id = 'AE-DFM'; Country = 'AE'; Name = 'Dubai Financial Market (DFM)'; Short = 'DFM' },
    @{ Id = 'AE-NASDAQDUBAI'; Country = 'AE'; Name = 'Nasdaq Dubai (equities)'; Short = 'Nasdaq Dubai' },
    @{ Id = 'US-NASDAQ'; Country = 'US'; Name = 'Nasdaq'; Short = 'Nasdaq' },
    @{ Id = 'US-NYSE'; Country = 'US'; Name = 'New York Stock Exchange (NYSE)'; Short = 'NYSE' },
    @{ Id = 'US-NYSEAMERICAN'; Country = 'US'; Name = 'NYSE American'; Short = 'NYSE American' }
)
$script:Countries = @('EG', 'SA', 'AE', 'US')

function Refresh-Market($run, [string]$country) {
    switch ($country) {
        'US' { Roster-US $run }
        'SA' { Roster-SA $run }
        'AE' { Roster-AE $run }
        'EG' { Roster-EG $run }
        default { RLog $run ('Unknown market ' + $country) }
    }
}

# Never deletes records. Missing from a complete roster => flagged missingSince ("not in latest source roster"), never "delisted".
function Merge-Roster($run, $src, [string]$venueId, $fresh, $meta) {
    $rel = 'listings/' + $venueId + '.json'
    $doc = SLoadD $rel
    $byKey = [System.Collections.Generic.Dictionary[string, object]]::new()
    foreach ($o in (ToList (G $doc 'records'))) { if ($o -is [System.Collections.IDictionary]) { $byKey[(GS $o 'key')] = $o } }
    $now = NowIso
    $prevActive = 0; foreach ($r in $byKey.Values) { if ($null -eq (GS $r 'missingSince')) { $prevActive++ } }
    $complete = ($fresh.Count -gt 0) -and ($prevActive -eq 0 -or $fresh.Count -ge 0.8 * $prevActive)
    $seen = New-Object 'System.Collections.Generic.HashSet[string]'
    $fields = @('ticker', 'name', 'nameAr', 'exchange', 'sector', 'isin', 'secType', 'issuerId', 'listingDate')
    $added = 0; $changed = 0; $unchanged = 0
    foreach ($r in $fresh) {
        $key = GS $r 'key'
        if ($null -eq $key -or -not $seen.Add($key)) { continue }
        if (-not $byKey.ContainsKey($key)) { $r['firstSeen'] = $now; $r['lastSeen'] = $now; $byKey[$key] = $r; $added++; continue }
        $cur = $byKey[$key]; $diffs = NL
        foreach ($f in $fields) {
            $a = GS $cur $f; $b = GS $r $f
            if ($null -ne $b -and $a -ne $b) { $diffs.Add((O @('field', $f, 'from', $a, 'to', $b, 'at', $now))); $cur[$f] = $r[$f] }
        }
        if ($null -ne (GS $cur 'missingSince')) { [void]$cur.Remove('missingSince'); $diffs.Add((O @('field', 'status', 'from', 'not in roster', 'to', 'listed', 'at', $now))) }
        $cur['lastSeen'] = $now
        if ($diffs.Count -gt 0) { $h = ListOf $cur 'changes'; $h.AddRange($diffs); while ($h.Count -gt 10) { $h.RemoveAt(0) }; $changed++ } else { $unchanged++ }
    }
    $flagged = 0
    if ($complete) {
        foreach ($k in @($byKey.Keys)) { $v = $byKey[$k]; if (-not $seen.Contains($k) -and $null -eq (GS $v 'missingSince')) { $v['missingSince'] = $now; $flagged++ } }
    }
    elseif ($fresh.Count -gt 0) { $meta['warning'] = "Source returned $($fresh.Count) records vs $prevActive previously; treated as incomplete, no records flagged." }
    Inc $src 'added' $added; Inc $src 'changed' ($changed + $flagged); Inc $src 'unchanged' $unchanged
    foreach ($k in @($meta.Keys)) { $doc[$k] = $meta[$k] }
    $v = $script:Venues | Where-Object { $_.Id -eq $venueId } | Select-Object -First 1
    $doc['venue'] = $venueId; $doc['country'] = $v.Country; $doc['name'] = $v.Name; $doc['retrievedAt'] = $now
    $active = 0; $miss = 0; foreach ($r in $byKey.Values) { if ($null -eq (GS $r 'missingSince')) { $active++ } else { $miss++ } }
    $doc['counts'] = O @('imported', $active, 'notInLatestRoster', $miss, 'addedThisRun', $added, 'changedThisRun', $changed, 'flaggedThisRun', $flagged, 'excluded', (G $meta 'excluded'), 'sourceRows', (G $meta 'sourceRows'))
    $sorted = NL
    foreach ($r in ($byKey.Values | Sort-Object { $t = GS $_ 'ticker'; if ($t) { $t } else { GS $_ 'name' } })) { $sorted.Add($r) }
    $doc['records'] = $sorted
    SSave $rel $doc
    RLog $run "  ${venueId}: $($fresh.Count) listings in source; added $added, changed $changed, flagged not-in-roster $flagged"
}
function Bump($h, [string]$k) { if ($h.ContainsKey($k)) { $h[$k] = $h[$k] + 1 } else { $h[$k] = 1 } }
function ToDict($h) { $d = ND; foreach ($k in $h.Keys) { $d[[string]$k] = $h[$k] }; return , $d }

# ---------------------------------------------------------------- USA
function Classify-US([string]$n) {
    if ($n -match '(?i)\bwarrants?\b') { return @('warrant', $null) }
    if ($n -match '(?i)\brights?\b' -and $n -notmatch '(?i)copyright') { return @('right', $null) }
    if ($n -match '(?i)\bunits?\b') { return @('unit', $null) }
    if ($n -match '(?i)\b(notes?|debentures?|bonds?)\b|\d(\.\d+)?%.*\bdue\b|\bdue \d{4}\b') { return @('debt', $null) }
    if ($n -match '(?i)preferred|preference|\bpfd\b|perpetual|depositary shares?,? each representing (a )?1/\d+') { return @('preferred', $null) }
    if ($n -match '(?i)\bfund\b|closed[- ]end|\betns?\b|exchange[- ]traded|\bmunicipal\b|\bincome trust\b') { return @('fund', $null) }
    if ($n -match '(?i)american depositary|depositary (shares?|receipts?)|\bADSs?\b|\bADRs?\b') { return @($null, 'Depositary receipt (ADR/ADS)') }
    $m = [regex]::Match($n, '\bClass ([A-Z])\b')
    if ($m.Success) { return @($null, ('Class ' + $m.Groups[1].Value + ' shares')) }
    if ($n -match '(?i)ordinary share') { return @($null, 'Ordinary shares') }
    return @($null, 'Common stock')
}
function IssuerName-US([string]$s) {
    $i = $s.IndexOf(' - ')
    if ($i -gt 0) { return $s.Substring(0, $i).Trim() }
    return ([regex]::Replace($s, '(?i)\s+(Class [A-Z] )?(Common Stock|Common Shares|Ordinary Shares|Common Units|Shares of Beneficial Interest|Subordinate Voting Shares)\b.*$', '')).Trim()
}
function NormTicker([string]$t) { return ([string]$t).Trim().ToUpperInvariant().Replace('.', '-').Replace('/', '-').Replace('$', '-P') }

function Roster-US($run) {
    $cik = @{}
    $secSrc = RSource $run 'sec:company_tickers_exchange' 'SEC EDGAR ticker-to-CIK map (issuer identity)' 'https://www.sec.gov/files/company_tickers_exchange.json'
    $sr = Http 'https://www.sec.gov/files/company_tickers_exchange.json' $script:SecUA
    if ($sr.Ok) {
        try {
            $j = JP (HttpText $sr)
            foreach ($row in $j['data']) { $c = ([long]$row[0]).ToString('D10'); $t = NormTicker ([string]$row[2]); if (-not $cik.ContainsKey($t)) { $cik[$t] = $c } }
            $secSrc['unchanged'] = $cik.Count
            RFinish $run $secSrc $true $null
        }
        catch { RFinish $run $secSrc $false ('parse: ' + $_.Exception.Message) }
    }
    else { RFinish $run $secSrc $false $sr.Error }
    if ($cik.Count -eq 0) { $cached = SLoadD 'cache/us-cik.json'; foreach ($k in $cached.Keys) { $cik[$k] = [string]$cached[$k] } }
    else { SSave 'cache/us-cik.json' (ToDict $cik) }

    # Nasdaq-listed
    $url = 'https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt'
    $src = RSource $run 'nasdaqtrader:nasdaqlisted' 'NasdaqTrader symbol directory - nasdaqlisted.txt' $url
    $r = Http $url
    if (-not $r.Ok) { RFinish $run $src $false $r.Error }
    else {
        try {
            $lines = (HttpText $r).Replace("`r", '').Split("`n")
            if (-not $lines[0].StartsWith('Symbol|Security Name')) { throw ('unexpected header: ' + $lines[0]) }
            $created = $null; $recs = NL; $ex = @{}; $rows = 0
            for ($i = 1; $i -lt $lines.Length; $i++) {
                $ln = $lines[$i]
                if ($ln.StartsWith('File Creation Time')) { $created = $ln.Split('|')[0].Replace('File Creation Time:', '').Trim(); continue }
                $f = $ln.Split('|'); if ($f.Length -lt 7) { continue }; $rows++
                if ($f[3] -eq 'Y') { Bump $ex 'test issue'; continue }
                if ($f[6] -eq 'Y') { Bump $ex 'ETF'; continue }
                $cl = Classify-US $f[1]
                if ($cl[0]) { Bump $ex $cl[0]; continue }
                $t = NormTicker $f[0]; $c = $cik[$t]
                $tier = switch ($f[2]) { 'Q' { 'Global Select' } 'G' { 'Global Market' } 'S' { 'Capital Market' } default { $f[2] } }
                if ($c) { $iid = 'US-' + $c } else { $iid = 'US-T-' + $t }
                $recs.Add((O @('key', ('US:NASDAQ:' + $f[0]), 'ticker', $f[0], 'name', (IssuerName-US $f[1]), 'securityName', $f[1], 'exchange', 'US-NASDAQ', 'secType', $cl[1], 'marketTier', $tier, 'issuerId', $iid, 'cik', $c)))
            }
            if ($recs.Count -lt 1000) { throw "only $($recs.Count) equity rows parsed" }
            $meta = O @('source', (O @('name', 'NasdaqTrader Symbol Directory (Nasdaq-listed securities file)', 'url', $url, 'kind', 'official exchange download (pipe-delimited)')),
                'sourceTimestamp', $created, 'sourceRows', $rows, 'excluded', (ToDict $ex),
                'coverage', (O @('status', 'complete', 'note', 'Full Nasdaq-listed file processed (no pagination). Excluded via the file''s ETF/test-issue flags and security-name rules: warrants, rights, units, notes, preferred, funds.')))
            Merge-Roster $run $src 'US-NASDAQ' $recs $meta
            RFinish $run $src $true $null
        }
        catch { RFinish $run $src $false $_.Exception.Message }
    }
    # Other-listed: NYSE (N) and NYSE American (A)
    $url = 'https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt'
    $src = RSource $run 'nasdaqtrader:otherlisted' 'NasdaqTrader symbol directory - otherlisted.txt (NYSE, NYSE American)' $url
    $r = Http $url
    if (-not $r.Ok) { RFinish $run $src $false $r.Error }
    else {
        try {
            $lines = (HttpText $r).Replace("`r", '').Split("`n")
            if (-not $lines[0].StartsWith('ACT Symbol|Security Name')) { throw ('unexpected header: ' + $lines[0]) }
            $created = $null; $nyse = NL; $amex = NL; $exN = @{}; $exA = @{}; $rowsN = 0; $rowsA = 0; $other = 0
            for ($i = 1; $i -lt $lines.Length; $i++) {
                $ln = $lines[$i]
                if ($ln.StartsWith('File Creation Time')) { $created = $ln.Split('|')[0].Replace('File Creation Time:', '').Trim(); continue }
                $f = $ln.Split('|'); if ($f.Length -lt 7) { continue }
                $exch = $f[2]
                if ($exch -ne 'N' -and $exch -ne 'A') { $other++; continue }
                if ($exch -eq 'N') { $ex = $exN; $rowsN++ } else { $ex = $exA; $rowsA++ }
                if ($f[6] -eq 'Y') { Bump $ex 'test issue'; continue }
                if ($f[4] -eq 'Y') { Bump $ex 'ETF'; continue }
                $cl = Classify-US $f[1]
                if ($cl[0]) { Bump $ex $cl[0]; continue }
                $t = NormTicker $f[0]; $c = $cik[$t]
                if ($c) { $iid = 'US-' + $c } else { $iid = 'US-T-' + $t }
                if ($exch -eq 'N') { $vid = 'US-NYSE'; $kp = 'NYSE' } else { $vid = 'US-NYSEAMERICAN'; $kp = 'NYSEAM' }
                $rec = O @('key', ('US:' + $kp + ':' + $f[0]), 'ticker', $f[0], 'name', (IssuerName-US $f[1]), 'securityName', $f[1], 'exchange', $vid, 'secType', $cl[1], 'issuerId', $iid, 'cik', $c)
                if ($exch -eq 'N') { $nyse.Add($rec) } else { $amex.Add($rec) }
            }
            if ($nyse.Count -lt 500) { throw "only $($nyse.Count) NYSE equity rows parsed" }
            $sm = O @('name', 'NasdaqTrader Symbol Directory (other-listed securities file)', 'url', $url, 'kind', 'official download (pipe-delimited)')
            Merge-Roster $run $src 'US-NYSE' $nyse (O @('source', $sm, 'sourceTimestamp', $created, 'sourceRows', $rowsN, 'excluded', (ToDict $exN), 'coverage', (O @('status', 'complete', 'note', 'All rows with exchange code N (NYSE) processed. ETFs/test issues excluded via file flags; warrants, rights, units, notes, preferred and funds excluded by security-name rules.'))))
            Merge-Roster $run $src 'US-NYSEAMERICAN' $amex (O @('source', $sm, 'sourceTimestamp', $created, 'sourceRows', $rowsA, 'excluded', (ToDict $exA), 'coverage', (O @('status', 'complete', 'note', 'All rows with exchange code A (NYSE American) processed, same exclusion rules.'))))
            RLog $run "  ($other rows on NYSE Arca, Cboe, IEX and other venues are outside scope and not imported)"
            RFinish $run $src $true $null
        }
        catch { RFinish $run $src $false $_.Exception.Message }
    }
}

# ---------------------------------------------------------------- Saudi Arabia
function Roster-SA($run) {
    $url = 'https://www.saudiexchange.sa/tadawul.eportal.theme.helper/ThemeSearchUtilityServlet'
    $src = RSource $run 'tadawul:search' 'Saudi Exchange securities search service (Main Market + Nomu)' $url
    $r = Http $url; $via = 'direct'; $text = $null; $savedNote = ''
    if (-not (Blocked $r)) { $text = HttpText $r }
    else {
        RLog $run ('  direct request refused (' + $r.Error + '); the site blocks scripted access. Looking for the list saved from your browser ...')
        $sv = Find-Saved { param($t) $t.TrimStart().StartsWith('[') -and $t.Contains('companyNameEN') -and $t.Contains('market_type') }
        if ($null -eq $sv) { RFinish $run $src $false ('Saudi Exchange blocks scripted requests (' + $r.Error + '). Browser-assisted import: open the list in your browser from the Refresh Center and save it (Ctrl+S) to Downloads or data\inbox, then run Import. Last good list kept.'); return }
        $text = $sv.Text; $via = 'browser'; $savedNote = ' Browser-assisted import: official list saved from a browser (' + $sv.Name + ', saved ' + $sv.Time.ToString('yyyy-MM-dd HH:mm') + ').'
        RLog $run ('  using browser-saved list ' + $sv.Path)
    }
    try {
        $all = JP $text
        $main = NL; $nomu = NL; $exM = @{}; $exS = @{}; $rowsM = 0; $rowsS = 0; $other = @{}
        foreach ($d in $all) {
            $mt = GS $d 'market_type'
            if ($mt -ne 'M' -and $mt -ne 'S') { Bump $other ([string]$mt); continue }
            if ($mt -eq 'M') { $ex = $exM; $rowsM++ } else { $ex = $exS; $rowsS++ }
            $name = GS $d 'companyNameEN'; if (-not $name) { $name = GS $d 'companyName' }
            if ($name -match '(?i)\bREIT\b|\bfund\b|\bETF\b|sukuk') { Bump $ex 'fund/REIT'; continue }
            $sym = GS $d 'symbol'
            if ($mt -eq 'M') { $vid = 'SA-MAIN' } else { $vid = 'SA-NOMU' }
            $rec = O @('key', ('SA:' + $sym), 'ticker', $sym, 'name', $name, 'nameAr', (GS $d 'companyNameAR'), 'tradingName', (GS $d 'tradingNameEn'), 'tradingNameAr', (GS $d 'tradingNameAr'),
                'exchange', $vid, 'isin', (GS $d 'isin'), 'secType', 'Ordinary shares', 'issuerId', ('SA-' + $sym))
            if ($mt -eq 'M') { $main.Add($rec) } else { $nomu.Add($rec) }
        }
        if ($main.Count -lt 150) { throw "only $($main.Count) Main Market equities parsed" }
        $kind = 'official exchange JSON used by saudiexchange.sa search'; if ($via -eq 'browser') { $kind = 'browser-assisted import of the official exchange JSON (site blocks scripted access)' }
        $sm = O @('name', 'Saudi Exchange securities search service (ThemeSearchUtilityServlet)', 'url', $url, 'kind', $kind)
        Merge-Roster $run $src 'SA-MAIN' $main (O @('source', $sm, 'sourceRows', $rowsM, 'excluded', (ToDict $exM), 'coverage', (O @('status', 'complete', 'note', ('Whole market-type M list processed in one response (no pagination). Funds/REITs excluded by name; sukuk, ETFs, derivatives and funds carry other market types and are not imported. Sector is not supplied by this source.' + $savedNote)))))
        Merge-Roster $run $src 'SA-NOMU' $nomu (O @('source', $sm, 'sourceRows', $rowsS, 'excluded', (ToDict $exS), 'coverage', (O @('status', 'complete', 'note', ('Whole market-type S (Nomu) list processed. Sector not supplied by this source.' + $savedNote)))))
        RLog $run ('  other instrument types in source (not imported): ' + (($other.Keys | ForEach-Object { "$_=$($other[$_])" }) -join ' '))
        $src['via'] = $via
        RFinish $run $src $true $null
    }
    catch { RFinish $run $src $false $_.Exception.Message }
}

# ---------------------------------------------------------------- UAE
function Roster-AE($run) {
    $url = 'https://api2.dfm.ae/web/widgets/v1/data'
    $src = RSource $run 'dfm:FreshSecuritiesLists' 'DFM listed-securities directory (DFM + Nasdaq Dubai)' ($url + ' (Command=FreshSecuritiesLists)')
    $en = Http $url $null 'Command=FreshSecuritiesLists&Language=en&lang=en' 'application/x-www-form-urlencoded'
    if (-not $en.Ok) { RFinish $run $src $false $en.Error }
    else {
        try {
            $je = JP (HttpText $en)
            $arName = @{}
            $ar = Http $url $null 'Command=FreshSecuritiesLists&Language=ar&lang=ar' 'application/x-www-form-urlencoded'
            if ($ar.Ok) { try { foreach ($d in (JP (HttpText $ar))['Equities']) { $arName[(GS $d 'SecuritySymbol')] = GS $d 'FullName' } } catch { } }
            $dfm = NL; $ndq = NL; $exD = @{}; $exN = @{}; $rowsD = 0; $rowsN = 0
            foreach ($d in $je['Equities']) {
                $isD = (GS $d 'Exchange') -eq 'DFM'
                if ($isD) { $ex = $exD; $rowsD++ } else { $ex = $exN; $rowsN++ }
                if ((G $d 'IsLinked') -eq $true) { Bump $ex 'rights issue / linked symbol'; continue }
                if ((G $d 'Active') -ne $true) { Bump $ex 'inactive in source (suspended/delisted)'; continue }
                $sym = GS $d 'SecuritySymbol'
                if ($isD) { $vid = 'AE-DFM'; $kp = 'DFM' } else { $vid = 'AE-NASDAQDUBAI'; $kp = 'NDQD' }
                $rec = O @('key', ('AE:' + $kp + ':' + $sym), 'ticker', $sym, 'name', (GS $d 'FullName'), 'nameAr', $arName[$sym], 'exchange', $vid, 'sector', (GS $d 'Sector'), 'listingDate', (GS $d 'ListingDate'), 'secType', 'Ordinary shares', 'issuerId', ('AE-' + $sym))
                if ($isD) { $dfm.Add($rec) } else { $ndq.Add($rec) }
            }
            if ($dfm.Count -lt 30) { throw "only $($dfm.Count) active DFM equities parsed" }
            $nEtf = (ToList (G $je 'ETFs')).Count; $nFund = (ToList (G $je 'Funds')).Count; $nReit = (ToList (G $je 'REITs')).Count
            $sm = O @('name', 'DFM listed-securities directory (FreshSecuritiesLists)', 'url', 'https://www.dfm.ae/the-exchange/market-information/listed-securities/equities', 'kind', 'official exchange website data service (public, no key)')
            Merge-Roster $run $src 'AE-DFM' $dfm (O @('source', $sm, 'sourceRows', $rowsD, 'excluded', (ToDict $exD), 'coverage', (O @('status', 'complete', 'note', "Whole Equities list processed (single response). ETFs ($nEtf), funds ($nFund), REITs ($nReit), bonds and sukuk are separate lists in the source and are not imported. Inactive and rights-issue symbols excluded."))))
            Merge-Roster $run $src 'AE-NASDAQDUBAI' $ndq (O @('source', $sm, 'sourceRows', $rowsN, 'excluded', (ToDict $exN), 'coverage', (O @('status', 'complete', 'note', 'Nasdaq Dubai equities as carried in DFM''s combined directory (nasdaqdubai.com not cross-checked). Inactive symbols excluded.'))))
            RFinish $run $src $true $null
        }
        catch { RFinish $run $src $false $_.Exception.Message }
    }
    $adx = SLoadD 'listings/AE-ADX.json'
    $adx['venue'] = 'AE-ADX'; $adx['country'] = 'AE'; $adx['name'] = 'Abu Dhabi Securities Exchange (ADX)'
    $adx['source'] = O @('name', 'None available', 'url', 'https://www.adx.ae/all-equities', 'kind', 'not retrieved')
    $adx['coverage'] = O @('status', 'not retrieved', 'note', 'ADX''s website loads its company list from an API that requires a token issued to the website (anonymous requests return 401 Unauthorized). No official downloadable list was found; third-party lists found were dated January 2024 and are not used.')
    if (-not $adx.ContainsKey('records')) { $adx['records'] = NL }
    $adx['counts'] = O @('imported', (ToList $adx['records']).Count)
    SSave 'listings/AE-ADX.json' $adx
    RLog $run '  AE-ADX: not retrieved (no permitted machine-readable source)'
}

# ---------------------------------------------------------------- Egypt
function Parse-Egx([string]$html) {
    $res = @{}
    $isinRx = [regex]'(?i)<td[^>]*>\s*(EG[A-Z0-9]{10})\s*</td>\s*<td[^>]*>([\s\S]*?)</td>'
    foreach ($nm in [regex]::Matches($html, '(?i)_lblName"[^>]*>([\s\S]*?)</span>')) {
        $from = $nm.Index + $nm.Length
        $m = $isinRx.Match($html, $from)
        if (-not $m.Success -or ($m.Index - $from) -gt 6000) { continue }
        $isin = $m.Groups[1].Value
        if (-not $res.ContainsKey($isin)) { $res[$isin] = @((HtmlText $nm.Groups[1].Value), $isin, (HtmlText $m.Groups[2].Value)) }
    }
    return , $res
}
function Roster-EG($run) {
    $url = 'https://www.egx.com.eg/en/ListedStocks.aspx'
    $src = RSource $run 'egx:listedstocks' 'EGX all listed securities - stocks (English + Arabic pages)' $url
    $isEgx = { param($t) $t.Contains('GridView2') -and $t.Contains('_lblName') }
    $isAr = { param($t) [regex]::IsMatch($t, '[\u0600-\u06FF]{3}.{0,200}_lblName|_lblName"[^>]*>\s*[\u0600-\u06FF]') }
    $r = Http $url; $rows = @{}; $via = 'direct'; $savedNote = ''
    if (-not (Blocked $r)) { $rows = Parse-Egx (HttpText $r) }
    if ($rows.Count -lt 100) {
        RLog $run ('  direct request did not return the list (' + $(if ($r.Ok) { 'bot-protection page' } else { $r.Error }) + '). Looking for the page saved from your browser ...')
        $sv = Find-Saved { param($t) (& $isEgx $t) -and -not (& $isAr $t) }
        if ($null -eq $sv) { RFinish $run $src $false 'EGX returns a bot-protection page to scripted requests. Browser-assisted import: open the EGX list in your browser from the Refresh Center and save it (Ctrl+S) to Downloads or data\inbox, then run Import. Last good list kept.'; return }
        $rows = Parse-Egx $sv.Text; $via = 'browser'
        $savedNote = ' Browser-assisted import: official page saved from a browser (' + $sv.Name + ', saved ' + $sv.Time.ToString('yyyy-MM-dd HH:mm') + ').'
        RLog $run ('  using browser-saved page ' + $sv.Path)
    }
    try {
        if ($rows.Count -lt 100) { throw "only $($rows.Count) rows parsed" }
        $arRows = @{}
        if ($via -eq 'direct') { $ar = Http 'https://www.egx.com.eg/ar/ListedStocks.aspx'; if (-not (Blocked $ar)) { $arRows = Parse-Egx (HttpText $ar) } }
        if ($arRows.Count -lt 100) { $sa = Find-Saved { param($t) (& $isEgx $t) -and (& $isAr $t) }; if ($sa) { $arRows = Parse-Egx $sa.Text } }
        $recs = NL; $exE = @{}
        foreach ($k in $rows.Keys) {
            $a = $rows[$k]; $an = $null; if ($arRows.ContainsKey($k)) { $an = $arRows[$k][0] }
            $nm = [regex]::Replace([string]$a[0], '\s+', ' ').Trim()
            if ($nm -match '(?i)\bETF\b|fund certificates|certificates of .*fund|real estate fund') { Bump $exE 'ETF / fund certificates'; continue }
            if ($nm -match '(?i)^subscription rights') { Bump $exE 'subscription rights'; continue }
            $st = 'Ordinary shares'
            if ($nm -match '(?i)preferred shares') { $st = 'Preferred shares (separate share class)' }
            elseif ($nm -match '(?i)in us dollars|\$\s*$') { $st = 'Ordinary shares - USD trading line' }
            $recs.Add((O @('key', ('EG:EGX:' + $k), 'ticker', $null, 'isin', $k, 'name', $nm, 'nameAr', $an, 'sector', $a[2], 'exchange', 'EG-EGX', 'secType', $st, 'issuerId', ('EG-' + $k))))
        }
        $note = 'The stocks page renders every listed stock in one table (no pagination); bonds and sukuk are on separate pages; ETF units, fund certificates and subscription rights that appear in the stocks table are excluded; preferred shares and USD trading lines are flagged as separate listings of the same issuer only where the source gives them their own ISIN. Trading symbols are not on this page (only on bot-protected company pages), so listings are identified by ISIN.' + $savedNote
        if ($arRows.Count -lt 100) { $note += ' Arabic page not available; Arabic names missing.' }
        $kind = 'official exchange web page (single server-rendered table)'; if ($via -eq 'browser') { $kind = 'browser-assisted import of the official exchange page (site blocks scripted access)' }
        Merge-Roster $run $src 'EG-EGX' $recs (O @('source', (O @('name', 'EGX - All Listed Securities: Stocks (ListedStocks.aspx)', 'url', $url, 'kind', $kind)), 'sourceRows', $rows.Count, 'excluded', (ToDict $exE), 'coverage', (O @('status', 'complete', 'note', $note))))
        $src['via'] = $via
        RFinish $run $src $true $null
    }
    catch { RFinish $run $src $false $_.Exception.Message }
}
