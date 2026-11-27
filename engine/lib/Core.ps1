# Equity Research Platform - core helpers (Windows PowerShell 5.1, no compiled code)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Web.Extensions
$script:JSS = New-Object System.Web.Script.Serialization.JavaScriptSerializer
$script:JSS.MaxJsonLength = [int]::MaxValue
$script:JSS.RecursionLimit = 4096
try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 -bor [Net.SecurityProtocolType]'Tls13' }
catch { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 }
[Net.ServicePointManager]::Expect100Continue = $false
$script:BrowserUA = 'EquityResearchPlatform/1.0 (personal equity research tool; Windows PowerShell)'
$script:SecUA = 'EquityResearchPlatform/1.0 (personal research tool; contact research@example.com)'
$script:Utf8 = New-Object System.Text.UTF8Encoding $false
$script:Inv = [Globalization.CultureInfo]::InvariantCulture

# ---------------------------------------------------------------- JSON / collections
function JP([string]$s) { if ($s.Length -gt 0 -and $s[0] -eq [char]0xFEFF) { $s = $s.Substring(1) }; return , ($script:JSS.DeserializeObject($s)) }
function JW($o) { try { return $script:JSS.Serialize($o) } catch { if ($_.Exception.Message -match 'circular') { return $script:JSS.Serialize((Clean $o)) }; throw } }
# rebuilds containers with plain .NET values (PowerShell pipeline output can carry PSObject wrappers the serializer cannot handle)
function Clean($o) {
    if ($null -eq $o) { return $null }
    $o = $o.PSObject.BaseObject
    if ($o -is [System.Collections.IDictionary]) {
        $n = [System.Collections.Generic.Dictionary[string, object]]::new()
        foreach ($k in @($o.Keys)) { $v = $o[$k]; if ($null -eq $v) { $n[[string]$k] = $null } elseif ($v -is [System.Collections.IDictionary] -or ($v -is [System.Collections.IEnumerable] -and $v -isnot [string])) { $n[[string]$k] = (Clean $v) } else { $n[[string]$k] = $v.PSObject.BaseObject } }
        return , $n
    }
    if ($o -is [System.Collections.IEnumerable] -and $o -isnot [string]) {
        $l = [System.Collections.Generic.List[object]]::new()
        foreach ($v in $o) { if ($null -eq $v) { $l.Add($null) } elseif ($v -is [System.Collections.IDictionary] -or ($v -is [System.Collections.IEnumerable] -and $v -isnot [string])) { $l.Add((Clean $v)) } else { $l.Add($v.PSObject.BaseObject) } }
        return , $l
    }
    return $o
}
function ND { return , ([System.Collections.Generic.Dictionary[string, object]]::new()) }
function NL { return , ([System.Collections.Generic.List[object]]::new()) }
function O([object[]]$kv) { $d = [System.Collections.Generic.Dictionary[string, object]]::new(); for ($i = 0; $i + 1 -lt $kv.Count; $i += 2) { $d[[string]$kv[$i]] = $kv[$i + 1] }; return , $d }
function G($d, [string]$k) { if ($null -ne $d -and $d -is [System.Collections.IDictionary] -and ([System.Collections.IDictionary]$d).Contains($k)) { return , ($d[$k]) }; return $null }
function GS($d, [string]$k) { $v = G $d $k; if ($null -eq $v) { return $null }; return [string]$v }
function GN($d, [string]$k) { $v = G $d $k; if ($null -eq $v -or $v -is [string] -and $v -eq '') { return $null }; try { return [double]$v } catch { return $null } }
function ToList($x) { $l = [System.Collections.Generic.List[object]]::new(); if ($null -ne $x) { if ($x -is [System.Collections.IDictionary] -or $x -is [string]) { $l.Add($x) } else { foreach ($i in $x) { $l.Add($i) } } }; return , $l }
function Child($d, [string]$k) { $v = G $d $k; if ($v -is [System.Collections.IDictionary]) { return , $v }; $n = ND; $d[$k] = $n; return , $n }
function ListOf($d, [string]$k) { $v = G $d $k; $l = ToList $v; $d[$k] = $l; return , $l }

# ---------------------------------------------------------------- misc
function NowIso { return [DateTime]::UtcNow.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'", $script:Inv) }
function IsoDate([DateTime]$d) { return $d.ToString('yyyy-MM-dd', $script:Inv) }
function ParseDate([string]$s) {
    if ([string]::IsNullOrWhiteSpace($s)) { return $null }
    $fmts = [string[]]@('yyyy-MM-dd', "yyyy-MM-dd'T'HH:mm:ss'Z'", 'dd/MM/yyyy', 'MMM dd, yyyy hh:mm:ss tt', 'MMM d, yyyy hh:mm:ss tt', 'MMM dd, yyyy', 'd/M/yyyy')
    $d = [DateTime]::MinValue
    if ([DateTime]::TryParseExact($s.Trim(), $fmts, $script:Inv, [Globalization.DateTimeStyles]'AdjustToUniversal, AssumeUniversal', [ref]$d)) { return $d }
    if ([DateTime]::TryParse($s, $script:Inv, [Globalization.DateTimeStyles]'AdjustToUniversal, AssumeUniversal', [ref]$d)) { return $d }
    return $null
}
function HtmlText([string]$s) {
    if ($null -eq $s) { return '' }
    $s = [regex]::Replace($s, '<script[\s\S]*?</script>', ' ', 'IgnoreCase')
    $s = [regex]::Replace($s, '<[^>]+>', ' ')
    $s = [System.Net.WebUtility]::HtmlDecode($s)
    return ([regex]::Replace($s, '\s+', ' ')).Trim()
}
function ParseNum([string]$s) {
    if ($null -eq $s) { return $null }
    $s = $s.Trim().Replace([string][char]0xA0, '').Replace(' ', '')
    if ($s -eq '' -or $s -eq '-' -or $s -eq '--' -or $s -eq [string][char]0x2014 -or $s -eq [string][char]0x2013) { return $null }
    $neg = $false
    if ($s.StartsWith('(') -and $s.EndsWith(')')) { $neg = $true; $s = $s.Substring(1, $s.Length - 2) }
    if ($s.StartsWith('-') -or $s.StartsWith([string][char]0x2212)) { $neg = -not $neg; $s = $s.Substring(1) }
    $s = $s.Replace(',', '')
    $v = 0.0
    if (-not [double]::TryParse($s, [Globalization.NumberStyles]::Float, $script:Inv, [ref]$v)) { return $null }
    if ($neg) { return - $v }; return $v
}
function Slug([string]$s) { return [regex]::Replace([string]$s, '[^A-Za-z0-9._-]+', '_') }
function ShortHash([string]$s) {
    $h = [Security.Cryptography.SHA1]::Create().ComputeHash($script:Utf8.GetBytes([string]$s))
    return (($h[0..5] | ForEach-Object { $_.ToString('x2') }) -join '')
}
function WriteAtomic([string]$p, [string]$text) {
    $tmp = $p + '.tmp'
    [IO.File]::WriteAllText($tmp, $text, $script:Utf8)
    try { if ([IO.File]::Exists($p)) { [IO.File]::Replace($tmp, $p, $null) } else { [IO.File]::Move($tmp, $p) } }
    catch { [IO.File]::Copy($tmp, $p, $true); try { [IO.File]::Delete($tmp) } catch { } }
}

# ---------------------------------------------------------------- HTTP
function WebEx($e) { $x = $e; while ($null -ne $x -and -not ($x -is [System.Net.WebException])) { $x = $x.InnerException }; return $x }
function Http([string]$url, [string]$ua = $null, [string]$body = $null, [string]$ctype = $null) {
    $res = @{ Ok = $false; Status = 0; Bytes = $null; Error = $null; Url = $url }
    for ($a = 1; $a -le 3; $a++) {
        try {
            $req = [System.Net.HttpWebRequest][System.Net.WebRequest]::Create($url)
            if ($body) { $req.Method = 'POST' } else { $req.Method = 'GET' }
            if ($ua) { $req.UserAgent = $ua } else { $req.UserAgent = $script:BrowserUA }
            if ($null -eq $script:Cookies) { $script:Cookies = New-Object System.Net.CookieContainer }; $req.CookieContainer = $script:Cookies   # keep session cookies a site sets, as any HTTP client does
            $req.Accept = '*/*'
            $req.Headers['Accept-Language'] = 'en-US,en;q=0.8'
            $req.AutomaticDecompression = [System.Net.DecompressionMethods]'GZip, Deflate'
            $req.Timeout = 90000; $req.ReadWriteTimeout = 180000
            if ($body) {
                $b = $script:Utf8.GetBytes($body); $req.ContentType = $ctype; $req.ContentLength = $b.Length
                $rs = $req.GetRequestStream(); $rs.Write($b, 0, $b.Length); $rs.Close()
            }
            $resp = $req.GetResponse()
            $st = $resp.GetResponseStream(); $ms = New-Object IO.MemoryStream; $st.CopyTo($ms); $st.Close()
            $res.Status = [int]$resp.StatusCode; $resp.Close()
            $res.Bytes = $ms.ToArray(); $res.Ok = $true; $res.Error = $null
            return $res
        }
        catch {
            $we = WebEx $_.Exception
            if ($null -ne $we -and $null -ne $we.Response) {
                $res.Status = [int]$we.Response.StatusCode; $res.Error = "HTTP $($res.Status) $($we.Message)"
                if ($res.Status -ge 400 -and $res.Status -lt 500 -and $res.Status -ne 429) { return $res }
            }
            elseif ($null -ne $we) { $res.Error = $we.Message }
            else { $res.Error = $_.Exception.Message }
        }
        Start-Sleep -Milliseconds (1500 * $a)
    }
    return $res
}
function HttpText($r) { if ($null -eq $r.Bytes) { return $null }; return $script:Utf8.GetString($r.Bytes) }

# ---------------------------------------------------------------- store
function InitStore([string]$root) {
    $script:Root = $root
    $script:Data = Join-Path $root 'data'
    if (-not [IO.Directory]::Exists($script:Data)) { [void][IO.Directory]::CreateDirectory($script:Data) }
}
function DPath([string]$rel) { return (Join-Path $script:Data ($rel -replace '/', '\')) }
function SLoad([string]$rel) { $p = DPath $rel; if (-not [IO.File]::Exists($p)) { return $null }; return , (JP ([IO.File]::ReadAllText($p, [Text.Encoding]::UTF8))) }
function SLoadD([string]$rel) { $d = SLoad $rel; if ($null -eq $d) { $d = ND }; return , $d }
function SSave([string]$rel, $o) { $p = DPath $rel; [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p)); WriteAtomic $p (JW $o) }
function SAppend([string]$rel, [string]$line) { $p = DPath $rel; [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($p)); [IO.File]::AppendAllText($p, $line + "`n", $script:Utf8) }
function Cfg([string]$name) { $p = Join-Path (Join-Path $script:Root 'config') $name; if (-not [IO.File]::Exists($p)) { return , (ND) }; $d = JP ([IO.File]::ReadAllText($p, [Text.Encoding]::UTF8)); if ($null -eq $d) { $d = ND }; return , $d }
function SaveCfg([string]$name, $o) { $p = Join-Path (Join-Path $script:Root 'config') $name; WriteAtomic $p (JW $o) }

# ---------------------------------------------------------------- run log
function NewRun([string]$op, [string]$target, [scriptblock]$out) {
    $id = [DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss', $script:Inv) + '-' + (ShortHash ($op + $target + [Guid]::NewGuid()))
    return @{ Id = $id; Op = $op; Target = $target; Started = (NowIso); Sources = (NL); Out = $out }
}
function RLog($run, [string]$s) {
    if ($run.Out) { & $run.Out $s }
    SAppend ('logs/' + $run.Id.Substring(0, 8) + '.log') ((Get-Date).ToString('HH:mm:ss') + ' ' + $s)
}
function RSource($run, [string]$key, [string]$label, [string]$url) {
    $d = O @('source', $key, 'label', $label, 'url', $url, 'attemptedAt', (NowIso), 'ok', $false, 'added', 0, 'changed', 0, 'unchanged', 0, 'filingsFound', 0, 'filingsNew', 0)
    $run.Sources.Add($d)
    RLog $run ('Checking ' + $label + ' ...')
    return , $d
}
function Inc($d, [string]$k, [int]$by) { $v = GN $d $k; if ($null -eq $v) { $v = 0 }; $d[$k] = [int]($v + $by) }
function RFinish($run, $src, [bool]$ok, [string]$err) {
    $src['finishedAt'] = NowIso; $src['ok'] = $ok
    if ($err) { $src['error'] = $err }
    $add = [int](GN $src 'added'); $ch = [int](GN $src 'changed'); $fn = [int](GN $src 'filingsNew')
    if (-not $ok) { $result = 'check failed' } elseif (($add + $ch + $fn) -eq 0) { $result = 'checked, no change' } else { $result = 'changed' }
    $src['result'] = $result
    $status = SLoadD 'status.json'
    $s = Child $status (GS $src 'source')
    $s['label'] = GS $src 'label'; $s['url'] = GS $src 'url'; $s['lastAttempt'] = GS $src 'attemptedAt'; $s['lastResult'] = $result
    if ($ok) { $s['lastSuccess'] = GS $src 'finishedAt'; [void]$s.Remove('lastError'); if ($result -eq 'changed') { $s['lastChange'] = GS $src 'finishedAt' } }
    else { $s['lastError'] = $err }
    SSave 'status.json' $status
    $extra = ''
    if ((GN $src 'filingsFound') -gt 0) { $extra = ", filings found $(GN $src 'filingsFound') (new $fn)" }
    $msg = '  -> ' + $result
    if ($err) { $msg += ' (' + $err + ')' }
    RLog $run ($msg + "  added $add, changed $ch, unchanged $(GN $src 'unchanged')" + $extra)
}
function RSave($run) {
    $rec = O @('id', $run.Id, 'operation', $run.Op, 'target', $run.Target, 'startedAt', $run.Started, 'finishedAt', (NowIso), 'sources', $run.Sources)
    SAppend 'runs.jsonl' (JW $rec)
}

# ---------------------------------------------------------------- pages saved from the user's own browser (sites that block scripted access)
function Saved-Pages {
    $dirs = @((DPath 'inbox'))
    $dl = Join-Path $env:USERPROFILE 'Downloads'; if ([IO.Directory]::Exists($dl)) { $dirs += $dl }
    $out = NL; $cut = [DateTime]::Now.AddDays(-45)
    foreach ($d in $dirs) {
        if (-not [IO.Directory]::Exists($d)) { continue }
        foreach ($f in [IO.Directory]::GetFiles($d)) {
            $fi = New-Object IO.FileInfo $f
            if ($fi.Length -lt 2000 -or $fi.Length -gt 30MB -or $fi.LastWriteTime -lt $cut) { continue }
            if ($fi.Extension -notmatch '^\.(html?|json|txt|mhtml?)$') { continue }
            $out.Add($fi)
        }
    }
    return , @($out | Sort-Object LastWriteTime -Descending)
}
function Find-Saved([scriptblock]$test) {
    foreach ($fi in (Saved-Pages)) {
        try { $t = [IO.File]::ReadAllText($fi.FullName, [Text.Encoding]::UTF8) } catch { continue }
        if (& $test $t) { return @{ Text = $t; Path = $fi.FullName; Time = $fi.LastWriteTime; Name = $fi.Name } }
    }
    return $null
}
function Blocked($r) { return (-not $r.Ok) -or ($r.Bytes.Length -lt 9000 -and (HttpText $r) -match '(?i)Access Denied|captcha|challenge|<body>\s*</body>') }
