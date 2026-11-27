# Financial extraction: discover filings, retrieve the latest report, extract figures, store with versioning.
$script:MetricKeys = @('revenue', 'opProfit', 'npOwners', 'assets', 'liabilities', 'equity', 'cfo', 'capex')
function IsInstant([string]$m) { return ($m -eq 'assets' -or $m -eq 'liabilities' -or $m -eq 'equity') }
function NewEx { return @{ Filings = (NL); Facts = (NL); Missing = (NL); Original = (NL); Name = $null; Method = $null; Note = $null; Currency = $null } }
function NewFact([string]$metric, [double]$value, [double]$scale, [string]$currency, $start, [string]$end, [string]$duration, [int]$months, [string]$label, $filingId, [string]$ref, [string]$method) {
    return , (O @('metric', $metric, 'value', $value, 'scale', $scale, 'currency', $currency, 'periodStart', $start, 'periodEnd', $end, 'duration', $duration, 'months', $months,
            'label', $label, 'filingId', $filingId, 'ref', $ref, 'method', $method, 'basis', 'consolidated'))
}
$script:TadawulProfileBase = 'https://www.saudiexchange.sa/wps/portal/saudiexchange/hidden/company-profile-main/!ut/p/z1/04_Sj9CPykssy0xPLMnMz0vMAfIjo8ziTR3NDIw8LAz83d2MXA0C3SydAl1c3Q0NvE30I4EKzBEKDMKcTQzMDPxN3H19LAzdTU31w8syU8v1wwkpK8hOMgUA-oskdg!!/?companySymbol='

# ================================================================ entry point
function Check-Issuer($run, [string]$issuerId) {
    $rel = 'issuers/' + (Slug $issuerId) + '.json'
    $doc = SLoadD $rel
    $doc['issuerId'] = $issuerId
    $country = $issuerId.Substring(0, 2)
    $regAll = Cfg 'issuer-sources.json'; $reg = G $regAll $issuerId
    if ($country -eq 'US' -and -not $issuerId.StartsWith('US-T-')) { $cik = $issuerId.Substring(3); $key = 'sec:' + $cik; $label = 'SEC EDGAR filings & XBRL facts - CIK ' + $cik; $url = 'https://data.sec.gov/submissions/CIK' + $cik + '.json'; $kind = 'sec'; $arg = $cik }
    elseif ($country -eq 'SA') { $sym = $issuerId.Substring(3); $key = 'tadawul:' + $sym; $label = 'Saudi Exchange company profile - ' + $sym; $url = $script:TadawulProfileBase + $sym; $kind = 'sa'; $arg = $sym }
    elseif ($country -eq 'AE') { $sym = $issuerId.Substring(3); $key = 'dfm:' + $sym; $label = 'DFM financial-report disclosures - ' + $sym; $url = 'https://www.dfm.ae/the-exchange/market-information/company/' + $sym + '/reports/financial-reports'; $kind = 'ae'; $arg = $sym }
    elseif ($null -ne $reg) { $key = 'ir:' + $issuerId; $label = GS $reg 'label'; $url = GS $reg 'page'; $kind = 'ir'; $arg = $reg }
    else {
        RLog $run ('No supported financial source for ' + $issuerId + ' (no exchange adapter and no registered issuer source).')
        $doc['lastCheck'] = O @('attemptedAt', (NowIso), 'result', 'no source', 'error', 'No repeatable financial source registered for this issuer.')
        SSave $rel $doc; return
    }
    $src = RSource $run $key $label $url
    $src['issuerId'] = $issuerId
    $lc = Child $doc 'lastCheck'; $lc['attemptedAt'] = GS $src 'attemptedAt'; $lc['source'] = $label; $lc['sourceUrl'] = $url
    try {
        switch ($kind) {
            'sec' { $ex = Ex-Sec $run $arg }
            'sa' { $ex = Ex-Tadawul $run $arg $issuerId }
            'ae' { $ex = Ex-Dfm $run $arg $issuerId }
            'ir' { $ex = Ex-IrPage $run $issuerId $arg }
        }
        Merge-Ex $doc $ex $src
        if ($ex.Name -and -not (GS $doc 'name')) { $doc['name'] = $ex.Name }
        $doc['source'] = O @('key', $key, 'label', $label, 'url', $url, 'method', $ex.Method, 'note', $ex.Note)
        RFinish $run $src $true $null
        $lc['result'] = GS $src 'result'; $lc['succeededAt'] = GS $src 'finishedAt'; [void]$lc.Remove('error')
    }
    catch {
        $msg = $_.Exception.Message
        if ($_.InvocationInfo) { $msg += ' [line ' + $_.InvocationInfo.ScriptLineNumber + ']' }
        RFinish $run $src $false $msg
        $lc['result'] = 'check failed'; $lc['error'] = $msg   # earlier filings and figures are kept untouched
    }
    SSave $rel $doc
    $cfg = Cfg 'tracked.json'; $tl = ListOf $cfg 'issuers'
    if (-not ($tl -contains $issuerId)) { $tl.Add($issuerId); SaveCfg 'tracked.json' $cfg }
}

# ================================================================ versioned, idempotent merge
function Merge-Ex($doc, $ex, $src) {
    $now = NowIso
    $filings = ListOf $doc 'filings'
    $fById = @{}; foreach ($f in $filings) { $fById[(GS $f 'id')] = $f }
    $fNew = 0
    foreach ($f in $ex.Filings) {
        $id = GS $f 'id'
        if (-not $fById.ContainsKey($id)) { $f['firstSeen'] = $now; $f['lastSeen'] = $now; $filings.Add($f); $fById[$id] = $f; $fNew++ }
        else { $cur = $fById[$id]; foreach ($k in @($f.Keys)) { if ($k -ne 'firstSeen') { $cur[$k] = $f[$k] } }; $cur['lastSeen'] = $now }
    }
    $facts = ListOf $doc 'facts'; $hist = ListOf $doc 'history'
    $byId = @{}; foreach ($f in $facts) { $byId[(GS $f 'id')] = $f }
    $added = 0; $changed = 0; $unchanged = 0
    foreach ($f in $ex.Facts) {
        $basis = GS $f 'basis'; if (-not $basis) { $basis = 'consolidated' }
        $id = (GS $f 'metric') + '|' + (GS $f 'periodEnd') + '|' + (GS $f 'duration') + '|' + $basis
        $f['id'] = $id; $f['extractedAt'] = $now
        if (-not $byId.ContainsKey($id)) { $f['firstSeen'] = $now; $facts.Add($f); $byId[$id] = $f; $added++; continue }
        $cur = $byId[$id]
        $sa = GN $cur 'scale'; if ($null -eq $sa) { $sa = 1 }; $sb = GN $f 'scale'; if ($null -eq $sb) { $sb = 1 }
        $a = (GN $cur 'value') * $sa; $b = (GN $f 'value') * $sb
        if ([Math]::Abs($a - $b) -le [Math]::Max($sb, [Math]::Abs($b) * 1e-9)) {
            foreach ($k in @('filingId', 'ref', 'label', 'publishedAt', 'sourceUpdated', 'page')) { if ($f.ContainsKey($k)) { $cur[$k] = $f[$k] } }
            $cur['lastConfirmed'] = $now; $unchanged++
        }
        else {
            $hist.Add((O @('id', $id, 'metric', (GS $cur 'metric'), 'periodEnd', (GS $cur 'periodEnd'), 'duration', (GS $cur 'duration'), 'value', $cur['value'], 'scale', $sa,
                        'filingId', (GS $cur 'filingId'), 'label', (GS $cur 'label'), 'publishedAt', (GS $cur 'publishedAt'), 'supersededAt', $now, 'supersededByFiling', (GS $f 'filingId'), 'newValue', $f['value'], 'kind', 'superseded')))
            $f['firstSeen'] = GS $cur 'firstSeen'
            $facts[$facts.IndexOf($cur)] = $f; $byId[$id] = $f; $changed++
        }
    }
    foreach ($ov in $ex.Original) {
        $id = (GS $ov 'metric') + '|' + (GS $ov 'periodEnd') + '|' + (GS $ov 'duration') + '|consolidated'
        $fid = GS $ov 'filingId'; $dup = $false
        foreach ($h in $hist) { if ((GS $h 'id') -eq $id -and (GS $h 'filingId') -eq $fid) { $dup = $true; break } }
        if ($dup) { continue }
        $ov['id'] = $id; $ov['kind'] = 'as originally reported'; $hist.Add($ov)
    }
    $used = @{}; foreach ($f in $facts) { $x = GS $f 'filingId'; if ($x) { $used[$x] = $true } }
    foreach ($f in $fById.Values) {
        $id = GS $f 'id'
        if ($used.ContainsKey($id)) { $f['status'] = 'figures extracted' }
        else { $note = GS $f 'extractNote'; if ($note) { $f['status'] = 'located - ' + $note } else { $f['status'] = 'located' } }
    }
    $doc['missing'] = $ex.Missing
    if ($ex.Currency) { $doc['currency'] = $ex.Currency }
    $src['filingsFound'] = $ex.Filings.Count; $src['filingsNew'] = $fNew
    $src['added'] = $added; $src['changed'] = $changed; $src['unchanged'] = $unchanged
}

# ================================================================ USA - SEC EDGAR (submissions + XBRL company facts)
$script:SecConcepts = [ordered]@{
    revenue     = @('us-gaap:Revenues', 'us-gaap:RevenueFromContractWithCustomerExcludingAssessedTax', 'us-gaap:SalesRevenueNet', 'us-gaap:RevenueFromContractWithCustomerIncludingAssessedTax', 'ifrs-full:Revenue')
    opProfit    = @('us-gaap:OperatingIncomeLoss', 'ifrs-full:ProfitLossFromOperatingActivities')
    npOwners    = @('us-gaap:NetIncomeLoss', 'ifrs-full:ProfitLossAttributableToOwnersOfParent')
    assets      = @('us-gaap:Assets', 'ifrs-full:Assets')
    liabilities = @('us-gaap:Liabilities', 'ifrs-full:Liabilities')
    equity      = @('us-gaap:StockholdersEquity', 'ifrs-full:EquityAttributableToOwnersOfParent')
    cfo         = @('us-gaap:NetCashProvidedByUsedInOperatingActivities', 'ifrs-full:CashFlowsFromUsedInOperatingActivities')
    capex       = @('us-gaap:PaymentsToAcquirePropertyPlantAndEquipment', 'us-gaap:PaymentsToAcquireProductiveAssets', 'ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities')
}
function Sec-Facts($cf, [string]$concept, $state) {
    if ($state.Cache.ContainsKey($concept)) { return , ($state.Cache[$concept]) }
    $state.Cache[$concept] = $null
    $p = $concept.Split(':'); $tax = G $cf $p[0]; if ($null -eq $tax) { return $null }
    $c = G $tax $p[1]; if ($null -eq $c) { return $null }
    $units = G $c 'units'; $unit = $null
    if (([System.Collections.IDictionary]$units).Contains('USD')) { $unit = 'USD' } else { foreach ($u in $units.Keys) { if ($u -match '^[A-Z]{3}$') { $unit = $u; break } } }
    if (-not $unit) { return $null }
    if (-not $state.Currency) { $state.Currency = $unit }
    $state.Labels[$concept] = GS $c 'label'
    $list = NL
    foreach ($e in $units[$unit]) {
        $endS = GS $e 'end'; $accn = GS $e 'accn'; if (-not $endS -or -not $accn) { continue }
        $endD = [DateTime]::ParseExact($endS, 'yyyy-MM-dd', $script:Inv)
        $stS = GS $e 'start'; $days = -1
        if ($stS) { $days = ($endD - [DateTime]::ParseExact($stS, 'yyyy-MM-dd', $script:Inv)).TotalDays }
        $list.Add(@{ End = $endD; EndS = $endS; Start = $stS; Days = $days; Accn = $accn; Form = (GS $e 'form'); Filed = (GS $e 'filed'); Val = [double](GN $e 'val') })
    }
    $state.Cache[$concept] = $list
    return , $list
}
function Ex-Sec($run, [string]$cik) {
    $ex = NewEx; $ex.Method = 'SEC EDGAR XBRL company facts (structured)'
    $ex.Note = 'Values are the XBRL facts filed with each 10-K/10-Q/20-F; labels are the taxonomy concept labels. The latest filing''s value is shown; earlier as-reported values are kept in history.'
    $sr = Http ('https://data.sec.gov/submissions/CIK' + $cik + '.json') $script:SecUA
    if (-not $sr.Ok) { throw ('submissions: ' + $sr.Error) }
    $sub = JP (HttpText $sr); $ex.Name = GS $sub 'name'
    $rec = $sub['filings']['recent']
    $acc = $rec['accessionNumber']; $form = $rec['form']; $fdate = $rec['filingDate']; $rdate = $rec['reportDate']; $pdoc = $rec['primaryDocument']
    $info = @{}; $annAcc = $null; $annEnd = $null; $annFiled = $null; $intAcc = $null; $intEnd = $null
    $annual = @('10-K', '20-F', '40-F'); $interim = @('10-Q')
    for ($i = 0; $i -lt $acc.Count; $i++) {
        $info[[string]$acc[$i]] = @([string]$form[$i], [string]$fdate[$i], [string]$rdate[$i], [string]$pdoc[$i])
        if (-not $annAcc -and $annual -contains [string]$form[$i]) { $annAcc = [string]$acc[$i]; $annEnd = [string]$rdate[$i]; $annFiled = [string]$fdate[$i] }
    }
    if (-not $annAcc) { throw 'no annual report (10-K/20-F/40-F) in recent filings' }
    for ($i = 0; $i -lt $acc.Count; $i++) { if ($interim -contains [string]$form[$i] -and [string]::CompareOrdinal([string]$fdate[$i], $annFiled) -gt 0) { $intAcc = [string]$acc[$i]; $intEnd = [string]$rdate[$i]; break } }
    $msg = '  latest annual ' + $info[$annAcc][0] + ' period ' + $annEnd; if ($intAcc) { $msg += '; latest interim ' + $info[$intAcc][0] + ' period ' + $intEnd }; RLog $run $msg
    $fr = Http ('https://data.sec.gov/api/xbrl/companyfacts/CIK' + $cik + '.json') $script:SecUA
    if (-not $fr.Ok) { throw ('companyfacts: ' + $fr.Error) }
    $cf = (JP (HttpText $fr))['facts']
    $fye = ParseDate $annEnd
    $targets = NL
    foreach ($y in 0, 1, 2) { $targets.Add(@($fye.AddYears(- $y), 'A')) }
    if ($intEnd) { $ie = ParseDate $intEnd; $targets.Add(@($ie, 'I')); $targets.Add(@($ie.AddYears(-1), 'I')) }
    $state = @{ Currency = $null; Labels = @{}; Cache = @{} }
    $usedAcc = @{}; $cikInt = [int64]$cik
    foreach ($metric in $script:MetricKeys) {
        $instant = IsInstant $metric
        foreach ($tg in $targets) {
            $tdate = $tg[0]
            if ($instant) { $durs = @('I') } elseif ($tg[1] -eq 'A') { $durs = @('FY') } else { $durs = @('Q', 'YTD') }
            foreach ($dur in $durs) {
                $found = $false
                foreach ($concept in $script:SecConcepts[$metric]) {
                    $list = Sec-Facts $cf $concept $state; if ($null -eq $list) { continue }
                    $cand = NL
                    foreach ($e in $list) {
                        if ([Math]::Abs(($e.End - $tdate).TotalDays) -gt 15) { continue }
                        if ($dur -eq 'I') { if ($e.Start) { continue } }
                        else {
                            if (-not $e.Start) { continue }
                            $days = $e.Days
                            if ($dur -eq 'FY' -and ($days -lt 340 -or $days -gt 380)) { continue }
                            if ($dur -eq 'Q' -and ($days -lt 80 -or $days -gt 100)) { continue }
                            if ($dur -eq 'YTD' -and ($days -lt 150 -or $days -gt 300)) { continue }
                        }
                        $cand.Add($e)
                    }
                    if ($cand.Count -eq 0) { continue }
                    $sorted = @($cand | Sort-Object { $_.Filed } -Descending)
                    $best = $sorted[0]; $usedAcc[$best.Accn] = $true
                    $st = $best.Start; $en = $best.EndS; $months = 0
                    if ($st) { $months = [int][Math]::Round($best.Days / 30.44) }
                    $refTxt = 'XBRL fact ' + $concept + ' - period '; if ($st) { $refTxt += $st + ' to ' } else { $refTxt += 'at ' }; $refTxt += $en + ' - ' + $best.Form + ' filed ' + $best.Filed
                    $fact = NewFact $metric $best.Val 1 $state.Currency $st $en $dur $months $state.Labels[$concept] $best.Accn $refTxt 'SEC XBRL'
                    $fact['concept'] = $concept; $fact['publishedAt'] = $best.Filed
                    $ex.Facts.Add($fact)
                    $seenAcc = @{}
                    foreach ($o in ($sorted | Select-Object -Skip 1)) {
                        $oa = $o.Accn; if ($seenAcc.ContainsKey($oa)) { continue }; $seenAcc[$oa] = $true
                        if ([Math]::Abs($o.Val - $best.Val) -le 0.5) { continue }
                        $ex.Original.Add((O @('metric', $metric, 'periodEnd', $en, 'duration', $dur, 'value', $o.Val, 'scale', 1, 'filingId', $oa, 'label', $state.Labels[$concept], 'publishedAt', $o.Filed, 'newValue', $best.Val, 'supersededByFiling', $best.Accn)))
                        $usedAcc[$oa] = $true
                    }
                    $found = $true; break
                }
                if (-not $found -and $metric -eq 'liabilities') {
                    $le = Sec-Facts $cf 'us-gaap:LiabilitiesAndStockholdersEquity' $state; $eq = Sec-Facts $cf 'us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest' $state
                    if ($le -and $eq) {
                        $a = @($le | Where-Object { -not $_.Start -and [Math]::Abs(($_.End - $tdate).TotalDays) -le 15 } | Sort-Object { $_.Filed } -Descending) | Select-Object -First 1
                        if ($a) {
                            $b = @($eq | Where-Object { $_.Accn -eq $a.Accn -and $_.EndS -eq $a.EndS -and -not $_.Start }) | Select-Object -First 1
                            if ($b) {
                                $fact = NewFact $metric ($a.Val - $b.Val) 1 $state.Currency $null $a.EndS 'I' 0 'Derived: Liabilities and Stockholders'' Equity minus Stockholders'' Equity incl. noncontrolling interest' $a.Accn ('Derived from XBRL facts us-gaap:LiabilitiesAndStockholdersEquity and us-gaap:StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest - ' + $a.Form + ' filed ' + $a.Filed) 'SEC XBRL (derived)'
                                $fact['derived'] = $true; $fact['publishedAt'] = $a.Filed; $ex.Facts.Add($fact); $usedAcc[$a.Accn] = $true; $found = $true
                            }
                        }
                    }
                }
                if (-not $found -and ($tdate -eq $fye -or ($intEnd -and $tdate -eq (ParseDate $intEnd)))) {
                    $ex.Missing.Add((O @('metric', $metric, 'periodEnd', (IsoDate $tdate), 'duration', $dur, 'reason', 'No matching XBRL fact in the filing (issuer may use a company-specific concept).')))
                }
            }
        }
    }
    $ex.Currency = $state.Currency
    $usedAcc[$annAcc] = $true; if ($intAcc) { $usedAcc[$intAcc] = $true }
    foreach ($a in $usedAcc.Keys) {
        $i4 = $info[$a]; $nd = $a.Replace('-', '')
        if ($i4) { $title = $i4[0]; if ($i4[2]) { $title += ' for period ended ' + $i4[2] }; $doc = $i4[3]; $pub = $i4[1]; $pe = $i4[2]; $fm = $i4[0] }
        else { $title = 'Filing ' + $a; $doc = $null; $pub = $null; $pe = $null; $fm = $null; foreach ($f in $ex.Facts) { if ((GS $f 'filingId') -eq $a) { $pub = GS $f 'publishedAt'; break } } }
        if ($doc) { $u = "https://www.sec.gov/Archives/edgar/data/$cikInt/$nd/$doc" } else { $u = "https://www.sec.gov/Archives/edgar/data/$cikInt/$nd/$a-index.htm" }
        $fl = O @('id', $a, 'source', 'SEC EDGAR', 'form', $fm, 'title', $title, 'periodEnd', $pe, 'publishedAt', $pub, 'url', $u, 'indexUrl', "https://www.sec.gov/Archives/edgar/data/$cikInt/$nd/", 'basis', 'consolidated')
        if ($a -eq $annAcc) { $fl['role'] = 'latest annual' }; if ($a -eq $intAcc) { $fl['role'] = 'latest interim' }
        $ex.Filings.Add($fl)
    }
    RLog $run "  $($ex.Facts.Count) XBRL figures selected; $($ex.Filings.Count) filings referenced"
    return $ex
}

# ================================================================ Saudi Arabia - Saudi Exchange structured statements + filing list
function Rows-Of([string]$html) {
    $rows = NL
    foreach ($tr in [regex]::Matches($html, '(?i)<tr[^>]*>([\s\S]*?)</tr>')) {
        $cells = NL
        foreach ($td in [regex]::Matches($tr.Groups[1].Value, '(?i)<t[dh][^>]*>([\s\S]*?)</t[dh]>')) { $cells.Add((HtmlText $td.Groups[1].Value)) }
        if ($cells.Count -gt 0) { $rows.Add($cells) }
    }
    return , $rows
}
function Ex-Tadawul($run, [string]$sym, [string]$issuerId) {
    $ex = NewEx; $ex.Method = 'Saudi Exchange structured financial information (company profile tables, from issuers'' XBRL filings)'
    $ex.Note = 'Annual and quarterly tables shown on the issuer''s Saudi Exchange profile. Quarterly income-statement rows are standalone quarters; quarterly cash-flow rows are year-to-date (opening cash equals the 1 January balance for every quarter of a year).'
    $url = $script:TadawulProfileBase + $sym
    $r = Http $url
    $html = $null; if (-not (Blocked $r)) { $html = HttpText $r }
    if ($null -eq $html -or -not $html.Contains('Attributable to Shareholders of the Issuer')) {
        if ($r.Ok) { $r.Error = 'HTTP ' + $r.Status + ' but the financial tables were not in the response' }
        RLog $run ('  profile page refused (' + $r.Error + '); looking for the profile saved from your browser ...')
        $sv = Find-Saved { param($t) $t.Contains('Attributable to Shareholders of the Issuer') -and [regex]::IsMatch($t, ('companySymbol=' + $sym + '\b|"symbol"\s*:\s*"?' + $sym + '\b|\(' + $sym + '\)|>' + $sym + '<')) }
        if ($null -eq $sv) { throw ('Saudi Exchange blocks scripted requests (' + $r.Error + '). Browser-assisted import: open this company''s profile from the Refresh Center, save it (Ctrl+S), then run Import.') }
        $html = $sv.Text; $ex.Method += ' - browser-assisted import (profile page saved ' + $sv.Time.ToString('yyyy-MM-dd HH:mm') + ')'
        RLog $run ('  using browser-saved profile ' + $sv.Path)
    }
    $fyeMonth = 12
    $fm = [regex]::Match($html, 'Financial Year End[\s\S]{0,300}?(\d{2})/(\d{2})'); if ($fm.Success) { $fyeMonth = [int]$fm.Groups[2].Value }
    # filing list (PDF statements, XBRL renderings)
    $filingByKey = @{}
    try {
        $b = [regex]::Match($html, '<base href="([^"]+)"').Groups[1].Value
        $relp = [regex]::Match($html, 'p0/IZ7_[^"''\s]*NJstatementsTabData=/').Value
        if ($b -and $relp) {
            $baseUri = New-Object Uri((New-Object Uri 'https://www.saudiexchange.sa'), $b)
            $lurl = (New-Object Uri($baseUri, ($relp + '?statementType=6&reportType=0&requestLocale=en&symbol=' + $sym))).ToString()
            $lr = Http $lurl
            if ($lr.Ok) {
                foreach ($tb in [regex]::Matches((HttpText $lr), '(?i)<table[^>]*>([\s\S]*?)</table>')) {
                    $t = $tb.Groups[1].Value; $isX = $t -match 'XBRL'
                    $years = @(); foreach ($ym in [regex]::Matches($t, '<th[^>]*>\s*(20\d\d)\s*</th>')) { $years += [string]$ym.Groups[1].Value }
                    foreach ($tr in [regex]::Matches($t, '(?i)<tr[^>]*>([\s\S]*?)</tr>')) {
                        $tds = @([regex]::Matches($tr.Groups[1].Value, '(?i)<td[^>]*>([\s\S]*?)</td>') | ForEach-Object { $_.Groups[1].Value })
                        if ($tds.Count -lt 2) { continue }
                        $kindT = HtmlText $tds[0]; if ($kindT -notmatch '^(Annual|Q[1-4])$') { continue }
                        for ($c = 1; $c -lt $tds.Count -and $c - 1 -lt $years.Count; $c++) {
                            $link = [regex]::Match($tds[$c], '(?i)href="([^"]+\.(pdf|html))"'); if (-not $link.Success) { continue }
                            $date = [regex]::Match((HtmlText $tds[$c]), '\d{4}-\d{2}-\d{2}').Value
                            $k = $kindT + '|' + $years[$c - 1]
                            if (-not $isX -and -not $filingByKey.ContainsKey($k)) {
                                if ($kindT -eq 'Annual') { $fp = 'FY'; $form = 'Annual financial statements'; $tt = 'Annual' } else { $fp = $kindT; $form = $kindT + ' interim financial statements'; $tt = $kindT }
                                $filingByKey[$k] = O @('id', $link.Groups[1].Value, 'source', 'Saudi Exchange', 'form', $form, 'fiscalYear', $years[$c - 1], 'fiscalPeriod', $fp,
                                    'title', ($tt + ' ' + $years[$c - 1] + ' financial statements (PDF)'), 'publishedAt', $date, 'url', ('https://www.saudiexchange.sa' + $link.Groups[1].Value), 'basis', 'consolidated')
                            }
                            elseif ($isX -and $filingByKey.ContainsKey($k) -and $link.Groups[2].Value -eq 'html') { $filingByKey[$k]['xbrlUrl'] = 'https://www.saudiexchange.sa' + $link.Groups[1].Value }
                        }
                    }
                }
            }
            else { RLog $run ('  filing list not retrieved: ' + $lr.Error) }
        }
    }
    catch { RLog $run ('  filing list parse error: ' + $_.Exception.Message) }
    # structured tables
    $tables = NL; $seenHdr = @{}
    foreach ($tb in [regex]::Matches($html, '(?i)<table[^>]*>([\s\S]*?)</table>')) {
        if ($tb.Value -notmatch '(?i)Attributable to Shareholders of the Issuer') { continue }
        $rows = Rows-Of $tb.Value; if ($rows.Count -lt 5) { continue }
        $hdr = ($rows[0] -join '|'); if ($seenHdr.ContainsKey($hdr)) { continue }; $seenHdr[$hdr] = $true
        $tables.Add($rows)
    }
    if ($tables.Count -eq 0) { throw 'no structured financial tables found on the profile page' }
    $map = [ordered]@{ revenue = '^(Total Revenue|Total Operating Income|Total Revenues|Insurance Revenue)'; npOwners = '^Net Profit \(Loss\) Attributable to Shareholders of the Issuer'; assets = '^Total Assets$'; liabilities = '^Total Liabilities$'; equity = '^Total Shareholders Equity'; cfo = '^Net Cash From Operating Activities' }
    foreach ($rows in $tables) {
        $dates = @(); for ($i = 1; $i -lt $rows[0].Count; $i++) { $dates += , (ParseDate $rows[0][$i]) }
        if ($dates.Count -eq 0 -or $null -eq $dates[0]) { continue }
        $annual = ($dates.Count -lt 2) -or ($null -eq $dates[1]) -or (($dates[0] - $dates[1]).TotalDays -gt 300)
        if ($annual) { $tableName = 'Annual' } else { $tableName = 'Quarterly' }
        $find = { param($rx) foreach ($rw in $rows) { if ($rw.Count -gt 0 -and $rw[0] -match ('(?i)' + $rx)) { return , $rw } }; return $null }
        $scaleRow = & $find '^All Figures in'; $curRow = & $find '^All Currency In'; $updRow = & $find '^Last Update Date'
        for ($c = 0; $c -lt $dates.Count; $c++) {
            if ($null -eq $dates[$c]) { continue }
            $end = [DateTime]$dates[$c]
            $sc = ''; if ($scaleRow -and $scaleRow.Count -gt $c + 1) { $sc = $scaleRow[$c + 1] }
            $scale = 1; if ($sc -match '(?i)thousand') { $scale = 1000 } elseif ($sc -match '(?i)million') { $scale = 1e6 }
            $cur = ''; if ($curRow -and $curRow.Count -gt $c + 1) { $cur = $curRow[$c + 1] }
            if ($cur -match '\$|USD') { $currency = 'USD' } else { $currency = 'SAR' }
            $ex.Currency = $currency
            $upd = $null; if ($updRow -and $updRow.Count -gt $c + 1) { $upd = $updRow[$c + 1] }
            $q = [int][Math]::Floor((($end.Month - $fyeMonth + 12) % 12) / 3)
            if ($annual) { $fp = 'FY' } elseif ($q -eq 0) { $fp = 'Q4' } else { $fp = 'Q' + $q }
            if ($fyeMonth -eq 12 -or $end.Month -le $fyeMonth) { $fy = $end.Year } else { $fy = $end.Year + 1 }
            if ($annual) { $fk = 'Annual|' + $fy } else { $fk = $fp + '|' + $fy }
            $filing = $filingByKey[$fk]; $filingId = $null; if ($filing) { $filingId = GS $filing 'id' }
            foreach ($metric in $map.Keys) {
                $rw = & $find $map[$metric]; if ($null -eq $rw -or $rw.Count -le $c + 1) { continue }
                $v = ParseNum $rw[$c + 1]; if ($null -eq $v) { continue }
                if (IsInstant $metric) { $dur = 'I'; $start = $null; $months = 0 }
                elseif ($annual) { $dur = 'FY'; $months = 12; $start = IsoDate ($end.AddDays(1).AddYears(-1)) }
                elseif ($metric -eq 'cfo') {
                    if ($fyeMonth -eq 12) { $sy = $end.Year } elseif ($end.Month -gt $fyeMonth) { $sy = $end.Year } else { $sy = $end.Year - 1 }
                    $fyStart = New-Object DateTime($sy, (($fyeMonth % 12) + 1), 1)
                    $months = ($end.Year - $fyStart.Year) * 12 + $end.Month - $fyStart.Month + 1; $start = IsoDate $fyStart
                    if ($months -eq 12) { $dur = 'FY' } else { $dur = 'YTD' }
                }
                else { $dur = 'Q'; $months = 3; $start = IsoDate ((New-Object DateTime($end.Year, $end.Month, 1)).AddMonths(-2)) }
                $refTxt = 'Saudi Exchange profile > Financial Information > ' + $tableName + ' table - column ' + (IsoDate $end) + ' - row ''' + $rw[0] + ''''
                if ($upd) { $refTxt += ' - exchange last update ' + $upd }
                $fact = NewFact $metric $v $scale $currency $start (IsoDate $end) $dur $months $rw[0] $filingId $refTxt 'Saudi Exchange structured table'
                $fact['fiscalYear'] = $fy; $fact['fiscalPeriod'] = $fp; $fact['sourceUrl'] = $url; $fact['sourceUpdated'] = $upd
                if ($filing) { $fact['publishedAt'] = GS $filing 'publishedAt' }
                $ex.Facts.Add($fact)
            }
        }
    }
    $latest = [string]($ex.Facts | ForEach-Object { GS $_ 'periodEnd' } | Sort-Object -Descending | Select-Object -First 1)
    foreach ($m in @('opProfit', 'capex')) { $ex.Missing.Add((O @('metric', $m, 'periodEnd', $latest, 'reason', 'Not included in the Saudi Exchange structured summary table; available only inside the PDF statements (not extracted for this source).'))) }
    $refd = @{}; foreach ($f in $ex.Facts) { $x = GS $f 'filingId'; if ($x) { $refd[$x] = $true } }
    $n = 0
    foreach ($f in ($filingByKey.Values | Sort-Object { GS $_ 'publishedAt' } -Descending)) { if ($refd.ContainsKey((GS $f 'id')) -or $n -lt 2) { $ex.Filings.Add($f); $n++ } }
    RLog $run "  $($ex.Facts.Count) figures from $($tables.Count) structured tables; $($filingByKey.Count) filings listed by the exchange"
    return $ex
}

# ================================================================ UAE - DFM disclosures + PDF extraction
function EndOfQuarter([int]$fy, [int]$fyeMonth, [int]$q) { $m = (New-Object DateTime($fy, $fyeMonth, 1)).AddMonths(-12 + 3 * $q); return (New-Object DateTime($m.Year, $m.Month, [DateTime]::DaysInMonth($m.Year, $m.Month))) }
function Ex-Dfm($run, [string]$sym, [string]$issuerId) {
    $ex = NewEx; $ex.Method = 'DFM disclosure feed (filing discovery) + PDF text extraction'
    $ex.Note = 'Filings discovered from DFM''s financial-report disclosures; figures read from the statement pages of the English PDF. Each figure keeps its PDF page and line label.'
    $fyeMonth = 12
    $pr = Http 'https://api2.dfm.ae/web/widgets/v1/data' $null ('Command=companyprofile&Language=en&lang=en&symbol=' + $sym) 'application/x-www-form-urlencoded'
    if ($pr.Ok) { try { $p = JP (HttpText $pr); $ex.Name = GS $p 'FullName'; $mm = [regex]::Match([string](GS $p 'FiscalYearEnd'), '(?i)(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)'); if ($mm.Success) { $fyeMonth = [DateTime]::ParseExact($mm.Value.Substring(0, 3), 'MMM', $script:Inv).Month } } catch { } }
    $lurl = 'https://api2.dfm.ae/efsah/v1/prototype_efsah?types=financial_reports&announcement_type=Disclosure&symbol=' + [Uri]::EscapeDataString($sym) + '&take=12&lang=en&cms_resources=true'
    $lr = Http $lurl; if (-not $lr.Ok) { throw ('disclosure feed: ' + $lr.Error) }
    $cands = NL
    foreach ($d in ((JP (HttpText $lr))['root'])) {
        $head = [string](GS $d 'headline'); $fp = $null; $fy = 0
        $qm = [regex]::Match($head, '(?i)(1st|2nd|3rd|first|second|third)\s+(qtr|quarter)\s+(of\s+)?(\d{4})')
        $ym = [regex]::Match($head, '(?i)year\s+(of\s+)?(\d{4})')
        if ($qm.Success) { $w = $qm.Groups[1].Value.ToLower(); if ($w.StartsWith('1') -or $w -eq 'first') { $fp = 'Q1' } elseif ($w.StartsWith('2') -or $w -eq 'second') { $fp = 'Q2' } else { $fp = 'Q3' }; $fy = [int]$qm.Groups[4].Value }
        elseif ($ym.Success) { $fp = 'FY'; $fy = [int]$ym.Groups[2].Value }
        if (-not $fp) { continue }
        $resList = @(); foreach ($x in (ToList (G $d 'resources'))) { if (([string](GS $x 'r_path')).ToLower().EndsWith('.pdf')) { $resList += , $x } }
        if ($resList.Count -eq 0) { continue }
        $en = $resList | Where-Object { (GS $_ 'language') -eq 'en' } | Select-Object -First 1; if (-not $en) { $en = $resList[0] }
        if ($fp -eq 'FY') { $pend = New-Object DateTime($fy, $fyeMonth, [DateTime]::DaysInMonth($fy, $fyeMonth)) } else { $pend = EndOfQuarter $fy $fyeMonth ([int]$fp.Substring(1)) }
        $pub = ParseDate (GS $d 'publication_date'); if ($pub) { $pubS = $pub.ToString('yyyy-MM-dd HH:mm') } else { $pubS = GS $d 'publication_date' }
        if ($fp -eq 'FY') { $form = 'Annual financial statements' } else { $form = $fp + ' interim financial statements' }
        $cands.Add((O @('id', ('dfm:' + (GS $en 'id')), 'source', 'DFM disclosures', 'form', $form, 'title', $head, 'fiscalYear', $fy, 'fiscalPeriod', $fp, 'periodEnd', (IsoDate $pend), 'publishedAt', $pubS,
                    'url', ('https://feeds.dfm.ae/documents' + [Uri]::EscapeUriString((GS $en 'r_path'))), 'announcementId', (GS $d 'id'), 'basis', 'consolidated')))
    }
    foreach ($c in $cands) { $ex.Filings.Add($c) }
    if ($cands.Count -eq 0) { $ex.Missing.Add((O @('metric', 'all', 'reason', 'No financial-statement disclosures with a PDF found in the DFM feed.'))); return $ex }
    Pdf-Latest $run $ex $issuerId $cands $fyeMonth
    return $ex
}
function Pdf-Latest($run, $ex, [string]$issuerId, $cands, [int]$fyeMonth) {
    $la = $cands | Where-Object { (GS $_ 'fiscalPeriod') -eq 'FY' } | Sort-Object { GS $_ 'periodEnd' } -Descending | Select-Object -First 1
    $li = $cands | Where-Object { (GS $_ 'fiscalPeriod') -ne 'FY' } | Sort-Object { GS $_ 'periodEnd' } -Descending | Select-Object -First 1
    if ($li -and $la -and [string]::CompareOrdinal((GS $li 'periodEnd'), (GS $la 'periodEnd')) -lt 0) { $li = $null }
    foreach ($f in @($la, $li)) { if ($f) { Pdf-Filing $run $ex $issuerId $f $fyeMonth } }
}

# ================================================================ registered issuer IR page (e.g. Egypt) + PDF extraction
function Ex-IrPage($run, [string]$issuerId, $reg) {
    $ex = NewEx; $ex.Method = 'Issuer investor-relations page (registered source) + PDF text extraction'; $ex.Note = GS $reg 'note'; $ex.Name = GS $reg 'name'
    $fyeMonth = 12; if (GN $reg 'fyeMonth') { $fyeMonth = [int](GN $reg 'fyeMonth') }
    $periodRx = GS $reg 'periodPattern'; if (-not $periodRx) { $periodRx = '\b(Q[1-4]|FY)\s*(20\d\d)\b' }
    # document sets in order of preference; the next set is tried only when the previous one yields no figures
    $specs = NL
    foreach ($d in (ToList (G $reg 'documents'))) { $specs.Add($d) }
    if ($specs.Count -eq 0) { $specs.Add((O @('pattern', (GS $reg 'documentPattern'), 'label', (GS $reg 'documentLabel'), 'basis', (GS $reg 'basis')))) }
    $pagesHtml = NL; $year = [DateTime]::UtcNow.Year
    foreach ($pt in (ToList (G $reg 'pages'))) {
        $yrs = @($year); if (([string]$pt).Contains('{year}')) { $yrs = @($year, ($year - 1)) }
        foreach ($y in $yrs) {
            $page = ([string]$pt).Replace('{year}', [string]$y)
            $r = Http $page; if (-not $r.Ok) { RLog $run ('  page ' + $page + ': ' + $r.Error); continue }
            $pagesHtml.Add(@($page, (HttpText $r), $y))
        }
    }
    if ($pagesHtml.Count -eq 0) { throw 'registered IR page(s) could not be retrieved' }
    $total = 0
    foreach ($spec in $specs) {
        $pattern = GS $spec 'pattern'; if (-not $pattern) { $pattern = '\.pdf' }
        $basis = GS $spec 'basis'; if (-not $basis) { $basis = 'consolidated' }
        $cands = @{}
        foreach ($ph in $pagesHtml) {
            $page = $ph[0]; $html = $ph[1]; $pageYear = $ph[2]; $curP = $null; $curY = 0
            # two page layouts are supported: a period heading followed by document links, or the period written in each link's text
            $items = NL
            if ((GS $reg 'periodIn') -eq 'linkText') {
                foreach ($a in [regex]::Matches($html, '(?is)<a[^>]+href="\s*([^"]+?\.pdf)\s*"[^>]*>(.*?)</a>')) {
                    $txt = HtmlText $a.Groups[2].Value; $pm = [regex]::Match($txt, $periodRx, 'IgnoreCase')
                    if ($pm.Success -and ($a.Groups[1].Value + ' ' + $txt) -match ('(?i)' + $pattern)) { $items.Add(@($pm.Groups[1].Value, $pm.Groups[2].Value, $a.Groups[1].Value)) }
                }
            }
            else {
                foreach ($m in [regex]::Matches($html, ('(?i)(' + $periodRx + ')|href="([^"]+\.pdf)"'))) {
                    if ($m.Groups[1].Success -and $m.Groups[1].Value.Length -gt 0) { $pm = [regex]::Match($m.Groups[1].Value, $periodRx, 'IgnoreCase'); $curP = $pm.Groups[1].Value; $curY = $pm.Groups[2].Value; continue }
                    $href = $m.Groups[$m.Groups.Count - 1].Value
                    if ($curP -and $href -match ('(?i)' + $pattern)) { $items.Add(@($curP, $curY, $href)) }
                }
            }
            foreach ($it in $items) {
                $pp = ([string]$it[0]).ToUpper().Replace(' ', ''); if ([string]$it[1]) { $curY = [int]$it[1] } else { $curY = [int]$pageYear }; $href = [string]$it[2]
                if ($pp -match '^([1-4])Q$') { $pp = 'Q' + $Matches[1] }
                switch ($pp) { 'H1' { $pp = 'Q2' } '6M' { $pp = 'Q2' } '9M' { $pp = 'Q3' } '3M' { $pp = 'Q1' } '12M' { $pp = 'FY' } }
                if ($pp -match '^(FY|Q4|FULLYEAR|ANNUAL)$') { $fp = 'FY' } elseif ($pp -match '^Q[1-3]$') { $fp = $pp } else { continue }
                if ($curY -lt $year - 2) { continue }   # only recent reports are tracked
                $abs = (New-Object Uri((New-Object Uri $page), $href)).ToString()
                if ($cands.ContainsKey($abs)) { continue }
                if ($fp -eq 'FY') { $pend = New-Object DateTime($curY, $fyeMonth, [DateTime]::DaysInMonth($curY, $fyeMonth)); $form = 'Annual financial statements' } else { $pend = EndOfQuarter $curY $fyeMonth ([int]$fp.Substring(1)); $form = $fp + ' interim financial statements' }
                $cands[$abs] = O @('id', ('ir:' + (ShortHash $abs)), 'source', (GS $reg 'label'), 'form', $form, 'title', ($fp + ' ' + $curY + ' - ' + (GS $spec 'label')), 'fiscalYear', $curY, 'fiscalPeriod', $fp,
                    'periodEnd', (IsoDate $pend), 'url', $abs, 'basis', $basis, 'discoveredOn', $page)
            }
        }
        foreach ($c in $cands.Values) { $ex.Filings.Add($c) }
        $total += $cands.Count
        if ($cands.Count -eq 0) { RLog $run ('  no documents matching ' + $pattern); continue }
        $f0 = $ex.Facts.Count; $m0 = $ex.Missing.Count
        RLog $run ('  trying ' + (GS $spec 'label') + ' (' + $cands.Count + ' documents)')
        Pdf-Latest $run $ex $issuerId @($cands.Values) $fyeMonth
        if ($ex.Facts.Count -gt $f0) {
            if ($m0 -gt 0) { $all = @($ex.Missing); $ex.Missing.Clear(); for ($q = 0; $q -lt $all.Count; $q++) { if ($q -ge $m0 -or (GS $all[$q] 'metric') -eq 'note') { $ex.Missing.Add($all[$q]) } } }
            break
        }
        $ex.Missing.Add((O @('metric', 'note', 'reason', ((GS $spec 'label') + ': no figures could be read (see filing notes); trying the next document set if one is registered.'))))
    }
    if ($total -eq 0) { throw 'no matching statement PDFs found on the registered IR page(s)' }
    return $ex
}

# ================================================================ PDF filing -> figures
function Pdf-Filing($run, $ex, [string]$issuerId, $f, [int]$fyeMonth) {
    $url = GS $f 'url'
    $dir = DPath ('docs/' + (Slug $issuerId)); [void][IO.Directory]::CreateDirectory($dir)
    $file = Join-Path $dir ((Slug ((GS $f 'fiscalPeriod') + '_' + (GS $f 'fiscalYear') + '_' + (ShortHash $url))) + '.pdf')
    if ([IO.File]::Exists($file) -and (New-Object IO.FileInfo $file).Length -gt 1000) { $pdf = [IO.File]::ReadAllBytes($file) }
    else {
        $r = Http $url
        if (-not $r.Ok) { $f['extractNote'] = 'download failed: ' + $r.Error; RLog $run ('  PDF download failed: ' + $r.Error); return }
        if ($r.Bytes.Length -lt 5 -or [Text.Encoding]::ASCII.GetString($r.Bytes, 0, 5) -ne '%PDF-') { $f['extractNote'] = 'download is not a PDF'; return }
        $pdf = $r.Bytes; [IO.File]::WriteAllBytes($file, $pdf)
    }
    $f['localCopy'] = 'data/docs/' + (Slug $issuerId) + '/' + [IO.Path]::GetFileName($file); $f['sizeBytes'] = $pdf.Length
    $annual = (GS $f 'fiscalPeriod') -eq 'FY'
    $t0 = Get-Date
    try {
        # stop reading once all three primary statements have been seen (plus two pages)
        $stop = { param($pages) $seen = 0; $last = -1; for ($i = 0; $i -lt $pages.Count; $i++) { $pg = $pages[$i]; if (([regex]::Matches($pg.Text, '\d{1,3}(,\d{3})+')).Count -lt 12) { continue }; $h = Sq (($pg.Lines | Select-Object -First 14 | ForEach-Object { $_.Text }) -join ' '); if ($h -match 'notestothe|separate|seperate|standalone') { continue }; if ($h -match 'statementof(consolidated)?cashflow|cashflowsstatement') { $seen = $seen -bor 4; $last = $i }; if ($h -match 'financialposition|balancesheet') { $seen = $seen -bor 2 }; if ($h -match 'profitorloss|statementofincome|incomestatement|comprehensiveincome') { $seen = $seen -bor 1 } }; return (($seen -band 5) -eq 5 -and $last -ge 0 -and $pages.Count -ge $last + 3) -or $pages.Count -ge 60 }
        $pages = Pdf-Extract $pdf $stop
    }
    catch { $f['extractNote'] = 'PDF could not be parsed: ' + $_.Exception.Message; RLog $run ('  PDF parse error: ' + $_.Exception.Message); return }
    $chars = 0; foreach ($p in $pages) { $chars += $p.Text.Length }
    RLog $run ('  PDF ' + (GS $f 'fiscalPeriod') + ' ' + (GS $f 'fiscalYear') + ": read $($pages.Count) pages, $chars text characters in " + [int]((Get-Date) - $t0).TotalSeconds + 's')
    $res = Fs-Find $pages $annual
    # scanned statements: pages without a text layer are read with the OCR built into Windows
    $ocrPages = @{}
    $complete = ((Fs-Has $res 'revenue') -or (Fs-Has $res 'opProfit')) -and (Fs-Has $res 'assets') -and (Fs-Has $res 'cfo')
    $blank = @(); foreach ($p in $pages) { if ($p.Text.Length -lt 60) { $blank += $p.Index } }
    if (-not $complete -and $blank.Count -gt 0) {
        if (Ocr-Init) {
            $t1 = Get-Date; $n = 0
            try {
                $odoc = Ocr-Open $file
                foreach ($ix in $blank) {
                    if ($n -ge 40 -or $ix -gt $odoc.PageCount) { break }
                    $op = Ocr-Page $odoc $ix; $n++
                    for ($k = 0; $k -lt $pages.Count; $k++) { if ($pages[$k].Index -eq $ix) { $pages[$k] = $op; break } }
                    $ocrPages[$ix] = $true
                    if (& $stop $pages) { $chk = Fs-Find $pages $annual; if (((Fs-Has $chk 'revenue') -or (Fs-Has $chk 'opProfit')) -and (Fs-Has $chk 'assets') -and (Fs-Has $chk 'cfo')) { break } }
                }
                RLog $run ("  OCR: read $n scanned page(s) with Windows OCR in " + [int]((Get-Date) - $t1).TotalSeconds + 's')
                $res = Fs-Find $pages $annual
            }
            catch { RLog $run ('  OCR failed: ' + $_.Exception.Message) }
        }
        else { RLog $run ('  scanned pages found but Windows OCR is not available: ' + $script:OcrError) }
    }
    if ($chars -lt 500 -and $ocrPages.Count -eq 0) {
        $f['extractNote'] = 'no text layer (scanned image PDF) and OCR not available - figures not extracted'
        $ex.Missing.Add((O @('metric', 'all', 'periodEnd', (GS $f 'periodEnd'), 'reason', ('The PDF has no text layer (scanned image) and Windows OCR could not read it: ' + $script:OcrError)))); return
    }
    if ($res.Currency) { $ex.Currency = $res.Currency }
    $pend = ParseDate (GS $f 'periodEnd'); $foundSet = @{}
    foreach ($hit in $res.Hits) {
        if (IsInstant $hit.Metric) { $dur = 'I'; $start = $null; $months = 0 }
        elseif ($hit.Months -eq 12) { $dur = 'FY'; $months = 12; $start = IsoDate ($pend.AddDays(1).AddYears(-1)) }
        elseif ($hit.Months -eq 3) { $dur = 'Q'; $months = 3; $start = IsoDate ((New-Object DateTime($pend.Year, $pend.Month, 1)).AddMonths(-2)) }
        else { $dur = 'YTD'; $months = $hit.Months; $start = IsoDate ((New-Object DateTime($pend.Year, $pend.Month, 1)).AddMonths( - ($months - 1))) }
        if ($hit.Prior) {
            if ($dur -eq 'I' -and -not $annual) { $end = New-Object DateTime(($pend.Year - 1), $fyeMonth, [DateTime]::DaysInMonth($pend.Year - 1, $fyeMonth)) } else { $end = $pend.AddYears(-1) }
            if ($start) { $start = IsoDate ((ParseDate $start).AddYears(-1)) }
        }
        else { $end = $pend }
        $refTxt = 'PDF page ' + $hit.Page + ' - line ''' + $hit.Line + ''''; if ($hit.Prior) { $refTxt += ' - comparative column' }
        $fact = NewFact $hit.Metric $hit.Value $res.Scale $res.Currency $start (IsoDate $end) $dur $months $hit.Label (GS $f 'id') $refTxt 'PDF text extraction'
        $fact['page'] = $hit.Page; $fact['publishedAt'] = GS $f 'publishedAt'; $fact['comparative'] = [bool]$hit.Prior
        if ($ocrPages.ContainsKey($hit.Page)) { $fact['method'] = 'PDF scanned page read by Windows OCR'; $fact['ocr'] = $true }
        $b = GS $f 'basis'; if ($b) { $fact['basis'] = $b }
        if ($hit.Prior) { $fact['note'] = 'Comparative figure as presented in this filing' }
        if ($ocrPages.ContainsKey($hit.Page)) { $fact['note'] = ((GS $fact 'note') + ' Read by optical character recognition from a scanned page - check against the filing.').Trim() }
        $ex.Facts.Add($fact); if (-not $hit.Prior) { $foundSet[$hit.Metric] = $true }
    }
    foreach ($m in $script:MetricKeys) {
        $has = $false; foreach ($h in $res.Hits) { if ($h.Metric -eq $m -and -not $h.Prior) { $has = $true; break } }
        if (-not $has) { $ex.Missing.Add((O @('metric', $m, 'periodEnd', (GS $f 'periodEnd'), 'reason', (Fs-Reason $res $m)))) }
    }
    $found = $foundSet.Count; $note = "$found of $($script:MetricKeys.Count) target figures found"
    if ($res.Scale -ne 1) { if ($res.Scale -eq 1000) { $u = 'thousands' } else { $u = 'millions' }; $note += " (amounts in $u of $($res.Currency))" }
    $f['extractNote'] = $note
    RLog $run ('  ' + $note)
}

# ================================================================ statement finder over PDF lines
$script:NumTok = [regex]::new('^\(?-?\s*\d{1,3}(,\d{3})+(\.\d+)?\)?$|^\(?-?\d{4,}(\.\d+)?\)?$|^\(?-?\d{1,3}(\.\d+)?\)?$|^-$|^–$|^—$', 'Compiled')
# labels are compared in "squashed" form (lower-case letters only): PDF text often loses or adds word spaces
function Sq([string]$s) { if ($null -eq $s) { return '' }; return [regex]::Replace($s.ToLowerInvariant(), '[^a-z]', '') }
$script:FsRx = @{
    revenue      = [regex]::new('^(total)?(operating)?(revenues?|sales)(fromcontracts?withcustomers)?(net)?$|^revenues?net$|^net(revenues?|sales)$|^revenuefrom(operations|services)$|^operatingrevenues?$')
    opProfit     = [regex]::new('^(operating(profit|income)|profitfromoperations|profitfromoperatingactivities|resultsfromoperatingactivities|incomefromoperations|operatingprofitforthe(year|period))$')
    assets       = [regex]::new('^totalassets$')
    liabilities  = [regex]::new('^totalliabilities$')
    equityOwners = [regex]::new('^(total)?equityattributableto(the)?(owners|equityholders|shareholders)(ofthe(company|parent|parentcompany|holdingcompany|group|bank))?$|^total(shareholders|stockholders)equity$|^equityattributableto(the)?(holding)?companys?shareholders$')
    equityTotal  = [regex]::new('^totalequity$')
    cfo          = [regex]::new('^net(cash|cashflows?)(generated|provided|inflows?|outflows?)?(from|by|in|used)*operatingactivities$|^cashflows?(generated)?fromoperatingactivities$')
    capex        = [regex]::new('^(purchases?|acquisitions?|payments?(made)?|additions|paid|cashpaid)(for|of|to)?(the)?(purchaseof|acquisitionof)?(propertyplantandequipment|propertyandequipment|fixedassets|plantandequipment)(and(intangibleassets|investmentpropert(y|ies)))?$|^capitalexpenditures?$')
}
$script:OwnersLine = [regex]::new('^(the)?(owners|equityholders|shareholders|holdingcompanys?shareholders|parentcompanys?shareholders|shareholdersofthe(holding)?company)(ofthe(company|parent|parentcompany|holdingcompany|group|bank))?$|^(holding|parent)company$|^equityholdersoftheparent$')
$script:ProfitAttr = [regex]::new('(profit|netincome|income|earnings)(loss)?(forthe(year|period))?(is)?attributableto|^attributableto$')
$script:CompAttr = [regex]::new('comprehensive(income|loss).*attributable')
$script:OwnersInline = [regex]::new('^(net)?(profit|income|earnings)(loss)?(forthe(year|period))?attributableto(the)?(owners|equityholders|shareholders)(ofthe(company|parent|holdingcompany|group|bank))?$')

function Fs-SplitOcr($line, $carry) {
    # scanned page: each amount is placed in the column whose header year it is right-aligned with
    $an = $line.Anchors; $cells = New-Object object[] $an.Count; $lab = NL; $seenNum = $false
    $gap = 0; if ($an.Count -ge 2) { $gap = ($an[$an.Count - 1] - $an[0]) / ($an.Count - 1) }
    foreach ($t in $line.Tokens) {
        $p = ([string]$t.T).Trim()
        if ($p -match '^\(?-?\d[\d.,]*\)?$' -or $p -eq '-') {
            if ($p -match '^\(?-?\d{1,2}\)?$' -and -not $seenNum) { continue }   # note reference
            $seenNum = $true
            $best = -1; $bd = 1e9; for ($k = 0; $k -lt $an.Count; $k++) { $dd = [Math]::Abs($t.X2 - $an[$k]); if ($dd -lt $bd) { $bd = $dd; $best = $k } }
            if ($best -lt 0 -or $bd -gt [Math]::Max(60, 0.45 * $gap)) { continue }
            $val = $null
            if ($p -match '^\(?-?\d{1,3}([.,]\d{3})+\)?$') { $val = ParseNum ($p.Replace('.', ',')) } elseif ($p -match '^\(?-?\d{6,}\)?$') { $val = ParseNum $p } elseif ($p -eq '-') { $val = 0 } else { $val = 'x' }
            if ($null -eq $cells[$best]) { $cells[$best] = $val } else { $cells[$best] = 'x' }   # two readings in one cell: unusable
            continue
        }
        if (-not $seenNum) { $lab.Add($p) }
    }
    $nums = NL; foreach ($c in $cells) { if ($c -is [string]) { $nums.Add($null) } else { $nums.Add($c) } }
    $label = ([regex]::Replace(($lab -join ' '), '\s+', ' ')).Trim()
    if (($label.Length -lt 3 -or ($label.Length -gt 0 -and [char]::IsLower($label[0]))) -and $null -ne $carry) { $label = ($carry + ' ' + $label).Trim() }
    $any = $false; foreach ($c in $nums) { if ($null -ne $c) { $any = $true } }
    if (-not $any) { $nums = NL }
    return @{ Label = $label; Nums = $nums; Raw = $line.Text; Ocr = $true; Anchored = $true }
}
function Fs-Split($line, $carry) {
    if ($line.Ocr -and $line.Anchors -and $line.Anchors.Count -ge 2) { return (Fs-SplitOcr $line $carry) }
    $lab = NL; $nums = NL; $inNums = $false
    foreach ($t in $line.Tokens) {
        $s = ([string]$t.T).Trim()
        if ($s -match '^[\d,().\-\s–—]+$') { $parts = $s.Split([char[]]@(' '), [StringSplitOptions]::RemoveEmptyEntries) } else { $parts = @($s) }
        foreach ($p0 in $parts) {
            $p = $p0.Trim()
            if ($line.Ocr -and $p -match '^\(?-?\d[\d.,]*\)?$' -and ($inNums -or $lab.Count -gt 0 -or $null -ne $carry)) {
                # OCR: accept only well-formed amounts; a garbled cell becomes an empty cell so the columns stay aligned
                $inNums = $true
                if ($p -match '^\(?-?\d{1,3}([.,]\d{3})+\)?$') { $nums.Add((ParseNum ($p.Replace('.', ',')))) }
                elseif ($p -match '^\(?-?\d{1,3}\)?$' -or $p -match '^\(?-?\d{4,}\)?$') { $nums.Add((ParseNum $p)) }
                else { $nums.Add($null) }
                continue
            }
            if ($script:NumTok.IsMatch($p.Replace(' ', '')) -and ($inNums -or $lab.Count -gt 0 -or $null -ne $carry)) { $inNums = $true; $nums.Add((ParseNum ($p.Replace([string][char]0x2013, '-').Replace([string][char]0x2014, '-')))) }
            elseif (-not $inNums) { $lab.Add($p) }
        }
    }
    $label = ($lab -join ' ')
    $label = [regex]::Replace($label, '\s+\(?\d{1,2}(\.\d{1,2})?[a-z]?\)?$', '')
    $label = ([regex]::Replace($label, '\s*[:\-–]\s*$', '')).Trim()
    if (($label.Length -lt 3 -or ($label.Length -gt 0 -and [char]::IsLower($label[0]))) -and $null -ne $carry) { $label = ($carry + ' ' + $label).Trim() }
    return @{ Label = ([regex]::Replace($label, '\s+', ' ')); Nums = $nums; Raw = $line.Text; Ocr = [bool]$line.Ocr }
}
function Fs-Pick($l, [int]$cols) {
    $n = [System.Collections.Generic.List[object]]::new(); foreach ($x in $l.Nums) { $n.Add($x) }
    if ($l.Anchored) { while ($n.Count -lt $cols) { $n.Add($null) }; if ($n.Count -gt $cols) { $n.RemoveRange($cols, $n.Count - $cols) }; return , $n }
    while ($n.Count -gt $cols -and $n.Count -gt 0 -and $null -ne $n[0] -and [Math]::Abs($n[0]) -lt 100) { $n.RemoveAt(0) }
    if ($n.Count -gt $cols) { $n.RemoveRange(0, $n.Count - $cols) }
    return , $n
}
function Fs-MonthsOf([string]$w) { switch ($w) { 'three' { 3 } '3' { 3 } 'six' { 6 } '6' { 6 } 'nine' { 9 } '9' { 9 } default { 3 } } }
function Fs-Columns($page, [bool]$annual) {
    $counts = @{}
    foreach ($ln in $page.Lines) { $l = Fs-Split $ln $null; $big = 0; foreach ($x in $l.Nums) { if ($null -ne $x -and [Math]::Abs($x) -ge 1000) { $big++ } }; if ($big -ge 2) { if ($counts.ContainsKey($big)) { $counts[$big]++ } else { $counts[$big] = 1 } } }
    $cols = 2; $bestN = -1; foreach ($k in $counts.Keys) { if ($counts[$k] -gt $bestN -or ($counts[$k] -eq $bestN -and $k -gt $cols)) { $bestN = $counts[$k]; $cols = $k } }
    $cols = [Math]::Max(2, [Math]::Min(4, $cols))
    if ($page.Ocr -and $page.Anchors -and $page.Anchors.Count -ge 2) { $cols = [Math]::Min(4, $page.Anchors.Count) }
    $head = [regex]::Replace((($page.Lines | Select-Object -First 18 | ForEach-Object { $_.Text }) -join ' ').ToLower(), '\s+', '')
    $lay = @{ Cols = $cols; Months = $null; IsPrior = $null }
    if ($annual -or $cols -lt 4) {
        $m = 12
        if (-not $annual) { $mm = [regex]::Match($head, '(three|six|nine|(?<!\d)3|(?<!\d)6|(?<!\d)9)-?months?'); if ($mm.Success) { $m = Fs-MonthsOf $mm.Groups[1].Value } else { $m = 3 } }
        # current and comparative are the first two columns; further columns (e.g. a restated opening balance) are not used
        $lay.Months = @(); $lay.IsPrior = @(); for ($i = 0; $i -lt $cols; $i++) { if ($i -lt 2) { $lay.Months += $m } else { $lay.Months += -1 }; $lay.IsPrior += (($i % 2) -eq 1) }
    }
    else {
        $iThree = -1; foreach ($kw in @('threemonth', 'three-month', '3month', '3-month', 'quarterended')) { $ix = $head.IndexOf($kw); if ($ix -ge 0 -and ($iThree -lt 0 -or $ix -lt $iThree)) { $iThree = $ix } }
        $ym = [regex]::Match($head, '(six|nine|(?<!\d)6|(?<!\d)9)-?months?'); $iYtd = -1; $ytd = 9; if ($ym.Success) { $iYtd = $ym.Index; $ytd = Fs-MonthsOf $ym.Groups[1].Value }
        $qFirst = ($iThree -ge 0) -and ($iYtd -lt 0 -or $iThree -lt $iYtd)
        $lay.Cols = 4
        if ($qFirst) { $lay.Months = @(3, 3, $ytd, $ytd) } else { $lay.Months = @($ytd, $ytd, 3, 3) }
        $lay.IsPrior = @($false, $true, $false, $true)
    }
    $yrs = @([regex]::Matches($head, '(?<!\d)(20\d\d)(?!\d)') | ForEach-Object { [int]$_.Value })
    if ($yrs.Count -ge 2 -and $yrs[0] -lt $yrs[1]) { $lay.IsPrior = @($lay.IsPrior | ForEach-Object { -not $_ }) }
    return $lay
}
function Fs-Add($res, [string]$metric, $l, $lay, [int]$page) {
    $v = Fs-Pick $l $lay.Cols
    if ($v.Count -eq 0) { return }
    if ($l.Ocr) {
        # OCR consistency check: current and comparative amounts of the same line must be of similar size
        for ($i = 0; $i + 1 -lt [Math]::Min($v.Count, $lay.Cols); $i += 2) {
            if ($null -ne $v[$i] -and $null -ne $v[$i + 1] -and $v[$i] -ne 0 -and $v[$i + 1] -ne 0) {
                $r = [Math]::Abs($v[$i] / $v[$i + 1]); if ($r -gt 8 -or $r -lt 0.125) { $res.Why[$metric] = 'Scanned page ' + $page + ': OCR amounts on this line failed a consistency check (current vs comparative); left blank.'; return }
            }
        }
        for ($i = 0; $i -lt $v.Count; $i++) { if ($null -ne $v[$i] -and [Math]::Abs($v[$i]) -lt 1000 -and $v[$i] -ne 0) { $v[$i] = $null } }
        $okCells = 0; foreach ($x in $v) { if ($null -ne $x) { $okCells++ } }
        if (-not $l.Anchored -and $okCells -ne $lay.Cols) { if (-not $res.Why.ContainsKey($metric)) { $res.Why[$metric] = 'Scanned page ' + $page + ': OCR could not read every column of the line, so values cannot be matched to periods reliably; left blank.' }; return }
    }
    $any = $false
    for ($i = 0; $i -lt [Math]::Min($v.Count, $lay.Cols); $i++) {
        if ($null -eq $v[$i] -or $lay.Months[$i] -lt 0) { continue }
        $line = $l.Raw; if ($line.Length -gt 160) { $line = $line.Substring(0, 160) }
        $res.Hits.Add(@{ Metric = $metric; Label = $l.Label; Line = $line; Value = [double]$v[$i]; Page = $page; Months = $lay.Months[$i]; Prior = $lay.IsPrior[$i] })
        $any = $true
    }
    if (-not $any) { $res.Why[$metric] = 'Line found on page ' + $page + ' but its value cells were blank or unreadable.' }
}
function Fs-Has($res, [string]$m) { foreach ($h in $res.Hits) { if ($h.Metric -eq $m) { return $true } }; return $false }
function Fs-Reason($res, [string]$m) { if ($res.Why.ContainsKey($m)) { return $res.Why[$m] }; return 'Line label not found on the statement pages of this PDF (layout or wording not recognised); left blank rather than guessed.' }
function Fs-Find($pages, [bool]$annual) {
    $res = @{ Hits = (NL); Scale = 1; Currency = $null; Why = @{} }
    $all = (($pages | Select-Object -First 25 | ForEach-Object { $_.Text }) -join "`n")
    $cur = [regex]::Match($all, '(?i)\b(AED|SAR|SR|USD|US\$|EGP|L\.E\.|LE|KWD|QAR|BHD|OMR)\b|Egyptian Pound|Saudi Riyal|UAE Dirham|Arab Emirates Dirham|US Dollar')
    if ($cur.Success) {
        $c = $cur.Value.ToUpper()
        if ($c -match 'EGYPT' -or $c -eq 'EGP' -or $c -eq 'L.E.' -or $c -eq 'LE') { $res.Currency = 'EGP' } elseif ($c -match 'SAUDI' -or $c -eq 'SR' -or $c -eq 'SAR') { $res.Currency = 'SAR' } elseif ($c -match 'DIRHAM' -or $c -eq 'AED') { $res.Currency = 'AED' } elseif ($c -match 'DOLLAR' -or $c.StartsWith('US')) { $res.Currency = 'USD' } else { $res.Currency = $c }
    }
    if ($all -match "(?i)'000|’000|\b000s?\b|in thousands|thousands of|\(thousands\)|thousand") { $res.Scale = 1000 } elseif ($all -match '(?i)in millions|millions of|\(millions\)') { $res.Scale = 1e6 }
    $isStmt = { param($p, $rx) $head = Sq (($p.Lines | Select-Object -First 14 | ForEach-Object { $_.Text }) -join ' '); $nc = ([regex]::Matches($p.Text, '\d{1,3}(,\d{3})+')).Count; return ($head -match $rx) -and $nc -ge 12 -and ($head -notmatch 'notestothe|tableofcontents|separate|seperate|standalone') }
    $pl = @($pages | Where-Object { & $isStmt $_ 'statementof(consolidated)?(profitorloss|income|comprehensiveincome)|incomestatement|statementofprofit' })
    $bs = @($pages | Where-Object { & $isStmt $_ 'statementof(consolidated)?financialposition|balancesheet' })
    $cf = @($pages | Where-Object { & $isStmt $_ 'statementof(consolidated)?cashflows?|cashflows?statement' })
    # unit: prefer what the statement pages themselves say (a thousands note elsewhere in a report must not rescale the statements)
    $hdr = (@($pl + $bs + $cf) | ForEach-Object { ($_.Lines | Select-Object -First 25 | ForEach-Object { $_.Text }) -join ' ' }) -join ' '
    if ($hdr.Length -gt 0) {
        if ($hdr -match "(?i)'000|\u2019000|in thousands|thousands of|\(thousands\)|\b000s\b|\b(EGP|AED|SAR|SR|USD|US\$|LE)\s*000\b") { $res.Scale = 1000 }
        elseif ($hdr -match '(?i)in millions|millions of|\(millions\)|\bmillion\b') { $res.Scale = 1e6 }
        elseif ($hdr -match '(?i)(amounts|figures)[^.]{0,40}\b(in|are in|expressed in)\b[^.]{0,30}(pounds|dirhams?|riyals?|dollars|EGP|AED|SAR|USD)') { $res.Scale = 1 }
        elseif ($hdr -match '(?<![A-Za-z])(EGP|AED|SAR|USD|L\.E\.)(?![A-Za-z])') { $res.Scale = 1 }   # bare currency column heading, no thousands marker
    }
    if ($pl.Count -eq 0) { foreach ($m in 'revenue', 'opProfit', 'npOwners') { $res.Why[$m] = 'Income statement not found in the PDF text.' } }
    $blank = @(); foreach ($p in ($pages | Select-Object -First 30)) { if ($p.Text.Length -lt 60) { $blank += $p.Index } }
    $hint = ''; if ($blank.Count -gt 0 -and $blank.Count -lt 10) { $hint = ' Page(s) ' + ($blank -join ', ') + ' have no extractable text (probably printed as an image), which may be where it is.' }
    if ($bs.Count -eq 0) { foreach ($m in 'assets', 'liabilities', 'equity') { $res.Why[$m] = 'Statement of financial position not found in the PDF text.' + $hint } }
    if ($cf.Count -eq 0) { foreach ($m in 'cfo', 'capex') { $res.Why[$m] = 'Cash-flow statement not found in the PDF text.' } }
    foreach ($p in ($pl | Select-Object -First 2)) {
        $lay = Fs-Columns $p $annual; $inAttr = $false; $carry = $null
        foreach ($ln in $p.Lines) {
            $l = Fs-Split $ln $carry
            if ($l.Nums.Count -eq 0) { if ($l.Label.Length -gt 0 -and $l.Label.Length -lt 90) { $carry = $l.Label } else { $carry = $null }; $sl = Sq $l.Label; if ($script:ProfitAttr.IsMatch($sl) -and -not $script:CompAttr.IsMatch($sl)) { $inAttr = $true }; if ($script:CompAttr.IsMatch($sl)) { $inAttr = $false }; continue }
            $carry = $null; $lab = Sq $l.Label
            if ($script:CompAttr.IsMatch($lab)) { $inAttr = $false }
            foreach ($m in 'revenue', 'opProfit') { if (-not (Fs-Has $res $m) -and $script:FsRx[$m].IsMatch($lab)) { Fs-Add $res $m $l $lay $p.Index } }
            if (-not (Fs-Has $res 'npOwners') -and ($script:OwnersInline.IsMatch($lab) -or ($inAttr -and $script:OwnersLine.IsMatch($lab)))) { Fs-Add $res 'npOwners' $l $lay $p.Index }
            if ($script:ProfitAttr.IsMatch($lab) -and -not $script:CompAttr.IsMatch($lab)) { $inAttr = $true }
        }
    }
    if (-not (Fs-Has $res 'npOwners') -and $pl.Count -gt 0) { $res.Why['npOwners'] = 'No ''profit attributable to owners'' line found on the income statement (the issuer may present only total profit); left blank rather than substituting total profit.' }
    foreach ($p in ($bs | Select-Object -First 2)) {
        $lay = Fs-Columns $p $true; $mo = @(); for ($q = 0; $q -lt $lay.Cols; $q++) { if ($q -lt 2) { $mo += 0 } else { $mo += -1 } }; $lay.Months = $mo; $lay.IsPrior = @($lay.IsPrior | Select-Object -First $lay.Cols); $carry = $null
        foreach ($ln in $p.Lines) {
            $l = Fs-Split $ln $carry
            if ($l.Nums.Count -eq 0) { if ($l.Label.Length -lt 90) { $carry = $l.Label } else { $carry = $null }; continue }
            $carry = $null; $lab = Sq $l.Label
            if (-not (Fs-Has $res 'assets') -and $script:FsRx.assets.IsMatch($lab)) { Fs-Add $res 'assets' $l $lay $p.Index }
            if (-not (Fs-Has $res 'liabilities') -and $script:FsRx.liabilities.IsMatch($lab)) { Fs-Add $res 'liabilities' $l $lay $p.Index }
            $ownersEq = $false; foreach ($h in $res.Hits) { if ($h.Metric -eq 'equity' -and (Sq $h.Label) -ne 'totalequity') { $ownersEq = $true; break } }
            if (-not $ownersEq -and $script:FsRx.equityOwners.IsMatch($lab)) { for ($k = $res.Hits.Count - 1; $k -ge 0; $k--) { if ($res.Hits[$k].Metric -eq 'equity') { $res.Hits.RemoveAt($k) } }; Fs-Add $res 'equity' $l $lay $p.Index }
            if (-not (Fs-Has $res 'equity') -and $script:FsRx.equityTotal.IsMatch($lab)) { Fs-Add $res 'equity' $l $lay $p.Index }
        }
    }
    foreach ($p in ($cf | Select-Object -First 2)) {
        $lay = Fs-Columns $p $annual
        if (-not $annual) { $ytd = ($lay.Months | Measure-Object -Maximum).Maximum; $lay = @{ Cols = 2; Months = @($ytd, $ytd); IsPrior = @($false, $true) } }
        $carry = $null
        foreach ($ln in $p.Lines) {
            $l = Fs-Split $ln $carry
            if ($l.Nums.Count -eq 0) { if ($l.Label.Length -lt 90) { $carry = $l.Label } else { $carry = $null }; continue }
            $carry = $null; $lab = Sq $l.Label
            if (-not (Fs-Has $res 'cfo') -and $script:FsRx.cfo.IsMatch($lab)) { Fs-Add $res 'cfo' $l $lay $p.Index }
            if (-not (Fs-Has $res 'capex') -and $script:FsRx.capex.IsMatch($lab)) { Fs-Add $res 'capex' $l $lay $p.Index }
        }
    }
    return $res
}
