# Minimal PDF text extractor in plain PowerShell (positions -> lines -> tokens) for financial statements.
# Handles classic and compressed object streams, FlateDecode, ToUnicode CMaps, simple/Type0 fonts,
# standard security handler with empty user password (RC4, AES-128, AES-256), Form XObjects.
$script:L1 = [Text.Encoding]::GetEncoding(28591)
$script:TokRx = [regex]::new('\G(?:[\s\x00]|%[^\r\n]*)*(<<|>>|\[|\]|\{|\}|\((?:\\[\s\S]|[^\\()]|\((?:\\[\s\S]|[^\\()]|\((?:\\[\s\S]|[^\\()])*\))*\))*\)|<[0-9A-Fa-f\s]*>|/[^\s\x00()<>\[\]{}/%]*|[^\s\x00()<>\[\]{}/%]+)', 'Compiled')
$script:ContentRx = [regex]::new('(<<|>>|\[|\]|\((?:\\[\s\S]|[^\\()]|\((?:\\[\s\S]|[^\\()]|\((?:\\[\s\S]|[^\\()])*\))*\))*\)|<[0-9A-Fa-f\s]*>|/[^\s\x00()<>\[\]{}/%]*|[^\s\x00()<>\[\]{}/%]+)', 'Compiled')
$script:NumRx = [regex]::new('^[+-]?(\d+\.?\d*|\.\d+)$', 'Compiled')
$script:Pad = [byte[]](0x28, 0xBF, 0x4E, 0x5E, 0x4E, 0x75, 0x8A, 0x41, 0x64, 0x00, 0x4E, 0x56, 0xFF, 0xFA, 0x01, 0x08, 0x2E, 0x2E, 0x00, 0xB6, 0xD0, 0x68, 0x3E, 0x80, 0x2F, 0x0C, 0xA9, 0xFE, 0x64, 0x53, 0x69, 0x7A)

# PDF values: number=[double], name=[string] starting with '/', string=@{S=<latin1 string>}, ref=@{R=num}, dict=Dictionary, array=List
function Pdf-StrBytes([string]$tok) {
    if ($tok.StartsWith('<')) {
        $h = [regex]::Replace($tok.Substring(1, $tok.Length - 2), '\s', ''); if ($h.Length % 2 -eq 1) { $h += '0' }
        $b = New-Object byte[] ($h.Length / 2); for ($i = 0; $i -lt $b.Length; $i++) { $b[$i] = [Convert]::ToByte($h.Substring($i * 2, 2), 16) }
        return , $b
    }
    $s = $tok.Substring(1, $tok.Length - 2)
    if ($s.IndexOf('\') -lt 0) { return , ($script:L1.GetBytes($s)) }
    $out = New-Object System.Collections.Generic.List[byte]
    for ($i = 0; $i -lt $s.Length; $i++) {
        $c = $s[$i]
        if ($c -ne '\') { $out.Add([byte][int]$c); continue }
        $i++; if ($i -ge $s.Length) { break }; $e = $s[$i]
        switch -CaseSensitive ($e) {
            'n' { $out.Add(10) } 'r' { $out.Add(13) } 't' { $out.Add(9) } 'b' { $out.Add(8) } 'f' { $out.Add(12) }
            "`r" { if ($i + 1 -lt $s.Length -and $s[$i + 1] -eq "`n") { $i++ } }
            "`n" { }
            default {
                if ($e -ge '0' -and $e -le '7') { $v = [int]$e - 48; $k = 0; while ($k -lt 2 -and $i + 1 -lt $s.Length -and $s[$i + 1] -ge '0' -and $s[$i + 1] -le '7') { $i++; $v = $v * 8 + ([int]$s[$i] - 48); $k++ }; $out.Add([byte]($v -band 255)) }
                else { $out.Add([byte][int]$e) }
            }
        }
    }
    return , ($out.ToArray())
}
function Pdf-Parse([string]$t, [ref]$pos) {
    $m = $script:TokRx.Match($t, $pos.Value)
    if (-not $m.Success) { $pos.Value = $t.Length; return $null }
    $tok = $m.Groups[1].Value; $pos.Value = $m.Index + $m.Length
    $c = $tok[0]
    if ($tok -eq '<<') {
        $d = [System.Collections.Generic.Dictionary[string, object]]::new()
        while ($true) {
            $save = $pos.Value; $m2 = $script:TokRx.Match($t, $pos.Value); if (-not $m2.Success) { break }
            $k = $m2.Groups[1].Value
            if ($k -eq '>>') { $pos.Value = $m2.Index + $m2.Length; break }
            $pos.Value = $m2.Index + $m2.Length
            if (-not $k.StartsWith('/')) { continue }
            $save = $pos.Value; $m3 = $script:TokRx.Match($t, $pos.Value)
            if ($m3.Success -and $m3.Groups[1].Value -eq '>>') { $pos.Value = $m3.Index + $m3.Length; break }
            $d[$k.Substring(1)] = Pdf-Parse $t $pos
        }
        return , $d
    }
    if ($tok -eq '[') {
        $l = [System.Collections.Generic.List[object]]::new()
        while ($true) {
            $m2 = $script:TokRx.Match($t, $pos.Value); if (-not $m2.Success) { break }
            if ($m2.Groups[1].Value -eq ']') { $pos.Value = $m2.Index + $m2.Length; break }
            $l.Add((Pdf-Parse $t $pos))
        }
        return , $l
    }
    if ($c -eq '(' -or ($c -eq '<' -and $tok -ne '<<')) { return @{ S = $script:L1.GetString((Pdf-StrBytes $tok)) } }
    if ($c -eq '/') { return [regex]::Replace($tok, '#([0-9A-Fa-f]{2})', { param($x) [string][char][Convert]::ToInt32($x.Groups[1].Value, 16) }) }
    if ($script:NumRx.IsMatch($tok)) {
        if ($tok -match '^\d+$') {
            $m2 = $script:TokRx.Match($t, $pos.Value)
            if ($m2.Success -and $m2.Groups[1].Value -match '^\d+$') {
                $m3 = $script:TokRx.Match($t, $m2.Index + $m2.Length)
                if ($m3.Success -and $m3.Groups[1].Value -ceq 'R') { $pos.Value = $m3.Index + $m3.Length; return @{ R = [int]$tok } }
            }
        }
        return [double]::Parse($tok, $script:Inv)
    }
    if ($tok -eq 'true') { return $true }; if ($tok -eq 'false') { return $false }; if ($tok -eq 'null') { return $null }
    return @{ Op = $tok }
}

function Pdf-Open([byte[]]$bytes) {
    $doc = @{ Bytes = $bytes; Text = $script:L1.GetString($bytes); Idx = @{}; Cache = @{}; Fonts = @{}; Key = $null; Aes = $false; Aes256 = $false; Enc = $false; EncObj = -1; StmIdentity = $false; Expanded = $false }
    foreach ($m in [regex]::Matches($doc.Text, '(?<![0-9])(\d{1,7})\s+(\d{1,5})\s+obj\b')) { $doc.Idx[[int]$m.Groups[1].Value] = @(($m.Index + $m.Length), [int]$m.Groups[2].Value) }
    Pdf-Crypt $doc
    return $doc
}
# returns @{V=value; S=streamStart; L=streamLen; N=num; G=gen} or $null
function Pdf-Obj($doc, [int]$num) {
    if ($doc.Cache.ContainsKey($num)) { return $doc.Cache[$num] }
    if (-not $doc.Idx.ContainsKey($num)) {
        if (-not $doc.Expanded) { Pdf-ExpandObjStm $doc; if ($doc.Cache.ContainsKey($num)) { return $doc.Cache[$num] } }
        return $null
    }
    $ix = $doc.Idx[$num]; $p = [int]$ix[0]
    $val = Pdf-Parse $doc.Text ([ref]$p)
    $o = @{ V = $val; S = -1; L = 0; N = $num; G = $ix[1]; ObjStm = $false }
    $sm = [regex]::Match($doc.Text.Substring($p, [Math]::Min(40, $doc.Text.Length - $p)), '^[\s\x00]*stream\r?\n')
    if ($sm.Success) {
        $s = $p + $sm.Length; $o.S = $s
        $len = -1
        if ($val -is [System.Collections.IDictionary] -and ([System.Collections.IDictionary]$val).Contains('Length')) {
            $lv = $val['Length']
            if ($lv -is [hashtable] -and $lv.ContainsKey('R')) { $lo = Pdf-Obj $doc $lv.R; if ($lo -and $lo.V -is [double]) { $len = [int]$lo.V } }
            elseif ($lv -is [double]) { $len = [int]$lv }
        }
        $fallback = $doc.Text.IndexOf('endstream', $s, [StringComparison]::Ordinal); if ($fallback -lt 0) { $fallback = $doc.Text.Length }
        if ($len -ge 0 -and $s + $len -le $doc.Text.Length -and $doc.Text.IndexOf('endstream', $s + $len, [Math]::Min(40, $doc.Text.Length - $s - $len), [StringComparison]::Ordinal) -ge 0) { $o.L = $len }
        else { $e = $fallback; while ($e -gt $s -and ($doc.Bytes[$e - 1] -eq 10 -or $doc.Bytes[$e - 1] -eq 13)) { $e-- }; $o.L = $e - $s }
    }
    $doc.Cache[$num] = $o
    return $o
}
function Pdf-R($doc, $v) { if ($v -is [hashtable] -and $v.ContainsKey('R')) { $o = Pdf-Obj $doc $v.R; if ($o) { return , ($o.V) }; return $null }; return , $v }
function Pdf-DG($doc, $d, [string]$k) { if ($d -is [System.Collections.IDictionary] -and ([System.Collections.IDictionary]$d).Contains($k)) { return , (Pdf-R $doc $d[$k]) }; return $null }

function Pdf-ExpandObjStm($doc) {
    $doc.Expanded = $true
    foreach ($m in [regex]::Matches($doc.Text, '/Type\s*/ObjStm')) {
        # find the object that contains this match
        $best = -1; $bestOff = -1
        foreach ($k in $doc.Idx.Keys) { $off = $doc.Idx[$k][0]; if ($off -le $m.Index -and $off -gt $bestOff) { $bestOff = $off; $best = $k } }
        if ($best -lt 0) { continue }
        try {
            $o = Pdf-Obj $doc $best; $bytes = Pdf-Stream $doc $o; if ($null -eq $bytes) { continue }
            $txt = $script:L1.GetString($bytes)
            $n = [int](Pdf-DG $doc $o.V 'N'); $first = [int](Pdf-DG $doc $o.V 'First')
            $hdr = $txt.Substring(0, [Math]::Min($first, $txt.Length)).Trim() -split '\s+'
            for ($i = 0; $i + 1 -lt $hdr.Length -and $i / 2 -lt $n; $i += 2) {
                $onum = [int]$hdr[$i]; $off = [int]$hdr[$i + 1]
                if ($doc.Idx.ContainsKey($onum) -or $doc.Cache.ContainsKey($onum)) { continue }
                $p = $first + $off
                $doc.Cache[$onum] = @{ V = (Pdf-Parse $txt ([ref]$p)); S = -1; L = 0; N = $onum; G = 0; ObjStm = $true }
            }
        }
        catch { }
    }
}

# ---------------- encryption (standard security handler, empty user password)
function Pdf-Trailer($doc) {
    $best = $null
    foreach ($m in [regex]::Matches($doc.Text, 'trailer[\s\x00]*<<')) { $p = $m.Index + 7; try { $d = Pdf-Parse $doc.Text ([ref]$p); if ($d -is [System.Collections.IDictionary] -and ($null -eq $best -or ([System.Collections.IDictionary]$d).Contains('Encrypt') -or ([System.Collections.IDictionary]$d).Contains('Root'))) { $best = $d } } catch { } }
    foreach ($m in [regex]::Matches($doc.Text, '/Type\s*/XRef')) {
        $bestK = -1; $bestOff = -1
        foreach ($k in $doc.Idx.Keys) { $off = $doc.Idx[$k][0]; if ($off -le $m.Index -and $off -gt $bestOff) { $bestOff = $off; $bestK = $k } }
        if ($bestK -ge 0) { $o = Pdf-Obj $doc $bestK; if ($o -and $o.V -is [System.Collections.IDictionary] -and ($null -eq $best -or ([System.Collections.IDictionary]$o.V).Contains('Encrypt') -or -not ([System.Collections.IDictionary]$best).Contains('Root'))) { $best = $o.V } }
    }
    return , $best
}
function Pdf-Crypt($doc) {
    $tr = Pdf-Trailer $doc; $doc.Trailer = $tr
    if ($null -eq $tr -or -not ([System.Collections.IDictionary]$tr).Contains('Encrypt')) { return }
    if ($tr['Encrypt'] -is [hashtable] -and $tr['Encrypt'].ContainsKey('R')) { $doc.EncObj = $tr['Encrypt'].R }
    $e = Pdf-R $doc $tr['Encrypt']; if (-not ($e -is [System.Collections.IDictionary])) { return }
    $doc.Enc = $true
    $v = [int](Pdf-DG $doc $e 'V'); $rv = [int](Pdf-DG $doc $e 'R')
    $O = $script:L1.GetBytes((Pdf-DG $doc $e 'O').S); $U = $script:L1.GetBytes((Pdf-DG $doc $e 'U').S)
    $pl = [long](Pdf-DG $doc $e 'P'); if ($pl -gt [int]::MaxValue) { $pl -= 4294967296 }; $P = [int]$pl
    $id0 = New-Object byte[] 0
    $ids = Pdf-DG $doc $tr 'ID'; if ($ids -and $ids.Count -gt 0 -and $ids[0] -is [hashtable]) { $id0 = $script:L1.GetBytes($ids[0].S) }
    $stmf = Pdf-DG $doc $e 'StmF'; if ($stmf -eq '/Identity') { $doc.StmIdentity = $true }
    $cfm = $null; $cf = Pdf-DG $doc $e 'CF'
    if ($cf -and $stmf -and ([System.Collections.IDictionary]$cf).Contains($stmf.Substring(1))) { $cfm = Pdf-DG $doc (Pdf-R $doc $cf[$stmf.Substring(1)]) 'CFM' }
    if ($v -ge 5) {
        $doc.Aes = $true; $doc.Aes256 = $true
        $salt = $U[40..47]
        if ($rv -ge 6) { $k = Pdf-Hash2B ([byte[]]@()) ([byte[]]$salt) ([byte[]]@()) } else { $k = [Security.Cryptography.SHA256]::Create().ComputeHash([byte[]]$salt) }
        $UE = $script:L1.GetBytes((Pdf-DG $doc $e 'UE').S)
        $doc.Key = Pdf-AesRaw $k (New-Object byte[] 16) $UE $false
        return
    }
    $doc.Aes = ($cfm -eq '/AESV2')
    if ($rv -eq 2) { $n = 5 } else { $ln = Pdf-DG $doc $e 'Length'; if ($null -eq $ln) { $ln = 40 }; $n = [int]$ln / 8 }
    $md5 = [Security.Cryptography.MD5]::Create()
    $ms = New-Object IO.MemoryStream
    $ms.Write($script:Pad, 0, 32); $ms.Write($O, 0, [Math]::Min(32, $O.Length)); $pb = [BitConverter]::GetBytes([int]$P); $ms.Write($pb, 0, 4); $ms.Write($id0, 0, $id0.Length)
    $em = Pdf-DG $doc $e 'EncryptMetadata'
    if ($rv -ge 4 -and $em -eq $false) { $ms.Write([byte[]](255, 255, 255, 255), 0, 4) }
    $h = $md5.ComputeHash($ms.ToArray())
    if ($rv -ge 3) { for ($i = 0; $i -lt 50; $i++) { $h = $md5.ComputeHash([byte[]]$h[0..($n - 1)]) } }
    $doc.Key = [byte[]]$h[0..($n - 1)]
}
function Pdf-Hash2B([byte[]]$pwd, [byte[]]$salt, [byte[]]$udata) {
    $K = [Security.Cryptography.SHA256]::Create().ComputeHash([byte[]]($pwd + $salt + $udata))
    $round = 0
    while ($true) {
        $one = [byte[]]($pwd + $K + $udata)
        $K1 = New-Object byte[] ($one.Length * 64); for ($i = 0; $i -lt 64; $i++) { [Buffer]::BlockCopy($one, 0, $K1, $i * $one.Length, $one.Length) }
        $a = [Security.Cryptography.Aes]::Create(); $a.Mode = 'CBC'; $a.Padding = 'None'; $a.Key = [byte[]]$K[0..15]; $a.IV = [byte[]]$K[16..31]
        $E = $a.CreateEncryptor().TransformFinalBlock($K1, 0, $K1.Length)
        $sum = 0; for ($i = 0; $i -lt 16; $i++) { $sum += $E[$i] }
        switch ($sum % 3) { 0 { $K = [Security.Cryptography.SHA256]::Create().ComputeHash($E) } 1 { $K = [Security.Cryptography.SHA384]::Create().ComputeHash($E) } default { $K = [Security.Cryptography.SHA512]::Create().ComputeHash($E) } }
        $round++
        if ($round -ge 64 -and $E[$E.Length - 1] -le ($round - 32)) { break }
        if ($round -gt 1000) { break }
    }
    return , ([byte[]]$K[0..31])
}
function Pdf-AesRaw([byte[]]$key, [byte[]]$iv, [byte[]]$data, [bool]$padded) {
    $a = [Security.Cryptography.Aes]::Create(); $a.Mode = 'CBC'; if ($padded) { $a.Padding = 'PKCS7' } else { $a.Padding = 'None' }; $a.Key = $key; $a.IV = $iv
    return , ($a.CreateDecryptor().TransformFinalBlock($data, 0, $data.Length))
}
function Pdf-Rc4([byte[]]$key, [byte[]]$d) {
    $s = New-Object byte[] 256; for ($i = 0; $i -lt 256; $i++) { $s[$i] = [byte]$i }
    $j = 0; for ($i = 0; $i -lt 256; $i++) { $j = ($j + $s[$i] + $key[$i % $key.Length]) -band 255; $t = $s[$i]; $s[$i] = $s[$j]; $s[$j] = $t }
    $o = New-Object byte[] $d.Length; $i = 0; $j = 0
    for ($n = 0; $n -lt $d.Length; $n++) { $i = ($i + 1) -band 255; $j = ($j + $s[$i]) -band 255; $t = $s[$i]; $s[$i] = $s[$j]; $s[$j] = $t; $o[$n] = $d[$n] -bxor $s[($s[$i] + $s[$j]) -band 255] }
    return , $o
}
function Pdf-Decrypt($doc, [byte[]]$d, [int]$num, [int]$gen) {
    if (-not $doc.Enc -or $null -eq $doc.Key -or $d.Length -eq 0) { return , $d }
    try {
        $k = $doc.Key
        if (-not $doc.Aes256) {
            $ms = New-Object IO.MemoryStream; $ms.Write($doc.Key, 0, $doc.Key.Length)
            $ms.WriteByte([byte]($num -band 255)); $ms.WriteByte([byte](($num -shr 8) -band 255)); $ms.WriteByte([byte](($num -shr 16) -band 255)); $ms.WriteByte([byte]($gen -band 255)); $ms.WriteByte([byte](($gen -shr 8) -band 255))
            if ($doc.Aes) { $ms.Write([byte[]](0x73, 0x41, 0x6C, 0x54), 0, 4) }
            $h = [Security.Cryptography.MD5]::Create().ComputeHash($ms.ToArray())
            $k = [byte[]]$h[0..([Math]::Min($doc.Key.Length + 5, 16) - 1)]
        }
        if ($doc.Aes) { if ($d.Length -lt 32) { return , $d }; return , (Pdf-AesRaw $k ([byte[]]$d[0..15]) ([byte[]]$d[16..($d.Length - 1)]) $true) }
        return , (Pdf-Rc4 $k $d)
    }
    catch { return , $d }
}

# ---------------- streams
function Pdf-Inflate([byte[]]$z) {
    $start = 0; if ($z.Length -gt 2 -and ($z[0] -band 0x0F) -eq 8) { $start = 2 }
    $out = New-Object IO.MemoryStream
    try { $src = [IO.MemoryStream]::new($z, $start, $z.Length - $start); $ds = [IO.Compression.DeflateStream]::new($src, [IO.Compression.CompressionMode]::Decompress); $buf = New-Object byte[] 65536; while (($n = $ds.Read($buf, 0, $buf.Length)) -gt 0) { $out.Write($buf, 0, $n) }; $ds.Close() } catch { }
    return , ($out.ToArray())
}
function Pdf-Predict([byte[]]$d, $p) {
    if (-not ($p -is [System.Collections.IDictionary]) -or -not ([System.Collections.IDictionary]$p).Contains('Predictor')) { return , $d }
    $pred = [int]$p['Predictor']; if ($pred -lt 10) { return , $d }
    $cols = 1; if (([System.Collections.IDictionary]$p).Contains('Columns')) { $cols = [int]$p['Columns'] }
    $row = $cols; $out = New-Object IO.MemoryStream; $prev = New-Object byte[] $row
    for ($i = 0; $i + $row -lt $d.Length + 1 -and $i -lt $d.Length; $i += $row + 1) {
        $type = $d[$i]; $cur = New-Object byte[] $row
        for ($j = 0; $j -lt $row -and $i + 1 + $j -lt $d.Length; $j++) {
            $x = [int]$d[$i + 1 + $j]; $a = 0; if ($j -ge 1) { $a = $cur[$j - 1] }; $b = $prev[$j]; $c = 0; if ($j -ge 1) { $c = $prev[$j - 1] }
            switch ($type) { 1 { $x += $a } 2 { $x += $b } 3 { $x += [Math]::Floor(($a + $b) / 2) } 4 { $pp = $a + $b - $c; $pa = [Math]::Abs($pp - $a); $pb = [Math]::Abs($pp - $b); $pc = [Math]::Abs($pp - $c); if ($pa -le $pb -and $pa -le $pc) { $x += $a } elseif ($pb -le $pc) { $x += $b } else { $x += $c } } }
            $cur[$j] = [byte]($x -band 255)
        }
        $out.Write($cur, 0, $row); $prev = $cur
    }
    return , ($out.ToArray())
}
function Pdf-Stream($doc, $o) {
    if ($null -eq $o -or $o.S -lt 0) { return $null }
    $raw = New-Object byte[] ([Math]::Max(0, $o.L)); [Buffer]::BlockCopy($doc.Bytes, $o.S, $raw, 0, $raw.Length)
    $d = $o.V
    $isX = (Pdf-DG $doc $d 'Type') -eq '/XRef'
    if ($doc.Enc -and -not $isX -and -not $doc.StmIdentity -and $o.N -ne $doc.EncObj) { $raw = Pdf-Decrypt $doc $raw $o.N $o.G }
    $f = Pdf-DG $doc $d 'Filter'; $dp = Pdf-DG $doc $d 'DecodeParms'
    $filters = @(); $parms = @()
    if ($f -is [string]) { $filters = @($f); $parms = @($dp) }
    elseif ($f -is [System.Collections.IList]) { for ($i = 0; $i -lt $f.Count; $i++) { $filters += (Pdf-R $doc $f[$i]); if ($dp -is [System.Collections.IList] -and $dp.Count -gt $i) { $parms += , (Pdf-R $doc $dp[$i]) } else { $parms += , $null } } }
    for ($i = 0; $i -lt $filters.Count; $i++) {
        $fn = $filters[$i]
        if ($fn -eq '/FlateDecode' -or $fn -eq '/Fl') { $raw = Pdf-Predict (Pdf-Inflate $raw) $parms[$i] }
        elseif ($fn -eq '/ASCIIHexDecode' -or $fn -eq '/AHx') { $raw = Pdf-StrBytes ('<' + $script:L1.GetString($raw).Replace('>', '') + '>') }
        else { return $null }
    }
    return , $raw
}

# ---------------- fonts
function Pdf-Glyph([string]$n) {
    if ($n.Length -eq 1) { return $n }
    $map = @{ space = ' '; comma = ','; period = '.'; hyphen = '-'; minus = '-'; parenleft = '('; parenright = ')'; zero = '0'; one = '1'; two = '2'; three = '3'; four = '4'; five = '5'; six = '6'; seven = '7'; eight = '8'; nine = '9'; colon = ':'; semicolon = ';'; slash = '/'; percent = '%'; ampersand = '&'; quoteright = "'"; quotesingle = "'"; quoteleft = "'"; quotedbl = '"'; endash = '-'; emdash = '-'; dollar = '$'; asterisk = '*'; plus = '+'; equal = '='; bracketleft = '['; bracketright = ']'; underscore = '_' }
    if ($map.ContainsKey($n)) { return $map[$n] }
    $m = [regex]::Match($n, '^uni([0-9A-Fa-f]{4})'); if ($m.Success) { return [string][char][Convert]::ToInt32($m.Groups[1].Value, 16) }
    return '?'
}
function Pdf-Utf16([string]$hex) {
    if ($hex.Length % 4 -ne 0) { $hex = $hex.PadLeft([Math]::Ceiling($hex.Length / 4) * 4, '0') }
    $sb = New-Object Text.StringBuilder
    for ($i = 0; $i + 4 -le $hex.Length; $i += 4) { [void]$sb.Append([char][Convert]::ToInt32($hex.Substring($i, 4), 16)) }
    return $sb.ToString()
}
function Pdf-Font($doc, $fref) {
    $key = $null; if ($fref -is [hashtable] -and $fref.ContainsKey('R')) { $key = $fref.R }
    if ($null -ne $key -and $doc.Fonts.ContainsKey($key)) { return $doc.Fonts[$key] }
    $fi = @{ CodeLen = 1; Uni = $null; W = @{}; DW = 500; Enc = $null }
    $f = Pdf-R $doc $fref
    if ($f -is [System.Collections.IDictionary]) {
        if ((Pdf-DG $doc $f 'Subtype') -eq '/Type0') {
            $fi.CodeLen = 2; $fi.DW = 1000
            $desc = Pdf-DG $doc $f 'DescendantFonts'
            if ($desc -and $desc.Count -gt 0) {
                $df = Pdf-R $doc $desc[0]
                $dw = Pdf-DG $doc $df 'DW'; if ($null -ne $dw) { $fi.DW = [double]$dw }
                $w = Pdf-DG $doc $df 'W'
                if ($w) {
                    $i = 0
                    while ($i -lt $w.Count - 1) {
                        $a = [int](Pdf-R $doc $w[$i]); $nx = Pdf-R $doc $w[$i + 1]
                        if ($nx -is [System.Collections.IList]) { for ($j = 0; $j -lt $nx.Count; $j++) { $fi.W[$a + $j] = [double](Pdf-R $doc $nx[$j]) }; $i += 2 }
                        else { if ($i + 2 -ge $w.Count) { break }; $b = [int]$nx; $ww = [double](Pdf-R $doc $w[$i + 2]); if ($b - $a -lt 5000) { for ($k = $a; $k -le $b; $k++) { $fi.W[$k] = $ww } }; $i += 3 }
                    }
                }
            }
        }
        else {
            $fc = Pdf-DG $doc $f 'FirstChar'; if ($null -eq $fc) { $fc = 0 }
            $ws = Pdf-DG $doc $f 'Widths'
            if ($ws) { for ($i = 0; $i -lt $ws.Count; $i++) { $fi.W[[int]$fc + $i] = [double](Pdf-R $doc $ws[$i]) } }
            $enc = New-Object string[] 256; for ($i = 0; $i -lt 256; $i++) { $enc[$i] = [string][char]$i }
            $w1252 = [Text.Encoding]::GetEncoding(1252); for ($i = 128; $i -lt 160; $i++) { $enc[$i] = $w1252.GetString([byte[]]@($i)) }
            $ed = Pdf-DG $doc $f 'Encoding'
            if ($ed -is [System.Collections.IDictionary]) {
                $diff = Pdf-DG $doc $ed 'Differences'
                if ($diff) { $code = 0; foreach ($x in $diff) { if ($x -is [double]) { $code = [int]$x } elseif ($x -is [string]) { if ($code -ge 0 -and $code -lt 256) { $enc[$code] = Pdf-Glyph $x.Substring(1) }; $code++ } } }
            }
            $fi.Enc = $enc
        }
        if (([System.Collections.IDictionary]$f).Contains('ToUnicode') -and $f['ToUnicode'] -is [hashtable]) {
            $bytes = Pdf-Stream $doc (Pdf-Obj $doc $f['ToUnicode'].R)
            if ($bytes) { Pdf-CMap $script:L1.GetString($bytes) $fi }
        }
    }
    if ($null -ne $key) { $doc.Fonts[$key] = $fi }
    return $fi
}
function Pdf-CMap([string]$s, $fi) {
    $fi.Uni = @{}
    $cs = [regex]::Match($s, 'begincodespacerange\s*<([0-9A-Fa-f]+)>'); if ($cs.Success) { $fi.CodeLen = [Math]::Max(1, $cs.Groups[1].Value.Length / 2) }
    foreach ($blk in [regex]::Matches($s, 'beginbfchar([\s\S]*?)endbfchar')) {
        foreach ($m in [regex]::Matches($blk.Groups[1].Value, '<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>')) { $fi.Uni[[Convert]::ToInt32($m.Groups[1].Value, 16)] = Pdf-Utf16 $m.Groups[2].Value }
    }
    foreach ($blk in [regex]::Matches($s, 'beginbfrange([\s\S]*?)endbfrange')) {
        foreach ($m in [regex]::Matches($blk.Groups[1].Value, '<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(<[0-9A-Fa-f]*>|\[[^\]]*\])')) {
            $lo = [Convert]::ToInt32($m.Groups[1].Value, 16); $hi = [Convert]::ToInt32($m.Groups[2].Value, 16); $dst = $m.Groups[3].Value
            if ($hi - $lo -gt 5000) { continue }
            if ($dst.StartsWith('[')) { $items = [regex]::Matches($dst, '<([0-9A-Fa-f]*)>'); for ($i = 0; $i -lt $items.Count -and $lo + $i -le $hi; $i++) { $fi.Uni[$lo + $i] = Pdf-Utf16 $items[$i].Groups[1].Value } }
            else {
                $hex = $dst.Trim('<', '>'); if ($hex.Length -eq 0) { continue }
                $base = Pdf-Utf16 $hex; if ($base.Length -eq 0) { continue }
                $pre = $base.Substring(0, $base.Length - 1); $last = [int]$base[$base.Length - 1]
                for ($c = $lo; $c -le $hi; $c++) { $fi.Uni[$c] = $pre + [string][char]($last + $c - $lo) }
            }
        }
    }
}

# ---------------- content streams -> text runs
function Pdf-Mul([double[]]$a, [double[]]$b) {
    return , ([double[]]@(($a[0] * $b[0] + $a[1] * $b[2]), ($a[0] * $b[1] + $a[1] * $b[3]), ($a[2] * $b[0] + $a[3] * $b[2]), ($a[2] * $b[1] + $a[3] * $b[3]), ($a[4] * $b[0] + $a[5] * $b[2] + $b[4]), ($a[4] * $b[1] + $a[5] * $b[3] + $b[5])))
}
function Pdf-Interpret($doc, [byte[]]$content, $res, [double[]]$ctm0, $runs, [int]$depth) {
    if ($null -eq $content -or $depth -gt 3) { return }
    $fonts = Pdf-DG $doc $res 'Font'; $xobj = Pdf-DG $doc $res 'XObject'
    $text = $script:L1.GetString($content)
    $toks = $script:ContentRx.Matches($text)
    $ops = [System.Collections.Generic.List[object]]::new()
    $ctm = [double[]]$ctm0.Clone(); $stack = New-Object System.Collections.Stack
    $tm = [double[]](1, 0, 0, 1, 0, 0); $tlm = [double[]](1, 0, 0, 1, 0, 0)
    $font = @{ CodeLen = 1; Uni = $null; W = @{}; DW = 500; Enc = $null }; $fs = 10.0; $tc = 0.0; $tw = 0.0; $th = 1.0; $tl = 0.0
    $n = $toks.Count; $i = 0
    while ($i -lt $n) {
        $tok = $toks[$i].Value; $i++
        $c = $tok[0]
        if ($c -eq '(' -or ($c -eq '<' -and $tok -ne '<<' -and $tok -ne '>>')) { $ops.Add(@{ B = (Pdf-StrBytes $tok) }); continue }
        if ($c -eq '/') { $ops.Add($tok); continue }
        if ($tok -eq '[') {
            $arr = [System.Collections.Generic.List[object]]::new()
            while ($i -lt $n -and $toks[$i].Value -ne ']') { $t2 = $toks[$i].Value; $i++; $c2 = $t2[0]; if ($c2 -eq '(' -or $c2 -eq '<') { $arr.Add(@{ B = (Pdf-StrBytes $t2) }) } elseif ($script:NumRx.IsMatch($t2)) { $arr.Add([double]::Parse($t2, $script:Inv)) } }
            $i++; $ops.Add($arr); continue
        }
        if ($tok -eq '<<') { $depthD = 1; while ($i -lt $n -and $depthD -gt 0) { if ($toks[$i].Value -eq '<<') { $depthD++ } elseif ($toks[$i].Value -eq '>>') { $depthD-- }; $i++ }; continue }
        if ($script:NumRx.IsMatch($tok)) { $ops.Add([double]::Parse($tok, $script:Inv)); continue }
        $k = $ops.Count
        switch -CaseSensitive ($tok) {
            'q' { $stack.Push(@($ctm.Clone(), $font, $fs, $tc, $tw, $th, $tl)) }
            'Q' { if ($stack.Count -gt 0) { $st = $stack.Pop(); $ctm = $st[0]; $font = $st[1]; $fs = $st[2]; $tc = $st[3]; $tw = $st[4]; $th = $st[5]; $tl = $st[6] } }
            'cm' { if ($k -ge 6) { $ctm = Pdf-Mul ([double[]]@($ops[$k - 6], $ops[$k - 5], $ops[$k - 4], $ops[$k - 3], $ops[$k - 2], $ops[$k - 1])) $ctm } }
            'BT' { $tm = [double[]](1, 0, 0, 1, 0, 0); $tlm = [double[]](1, 0, 0, 1, 0, 0) }
            'Tf' { if ($k -ge 2) { $fn = $ops[$k - 2]; $fs = [double]$ops[$k - 1]; if ($fn -is [string] -and $fonts -is [System.Collections.IDictionary] -and ([System.Collections.IDictionary]$fonts).Contains($fn.Substring(1))) { $font = Pdf-Font $doc $fonts[$fn.Substring(1)] } } }
            'Tc' { if ($k -ge 1) { $tc = [double]$ops[$k - 1] } }
            'Tw' { if ($k -ge 1) { $tw = [double]$ops[$k - 1] } }
            'Tz' { if ($k -ge 1) { $th = [double]$ops[$k - 1] / 100.0 } }
            'TL' { if ($k -ge 1) { $tl = [double]$ops[$k - 1] } }
            'Td' { if ($k -ge 2) { $tlm = Pdf-Mul ([double[]]@(1, 0, 0, 1, $ops[$k - 2], $ops[$k - 1])) $tlm; $tm = [double[]]$tlm.Clone() } }
            'TD' { if ($k -ge 2) { $tl = - [double]$ops[$k - 1]; $tlm = Pdf-Mul ([double[]]@(1, 0, 0, 1, $ops[$k - 2], $ops[$k - 1])) $tlm; $tm = [double[]]$tlm.Clone() } }
            'Tm' { if ($k -ge 6) { $tlm = [double[]]@($ops[$k - 6], $ops[$k - 5], $ops[$k - 4], $ops[$k - 3], $ops[$k - 2], $ops[$k - 1]); $tm = [double[]]$tlm.Clone() } }
            'T*' { $tlm = Pdf-Mul ([double[]]@(1, 0, 0, 1, 0, - $tl)) $tlm; $tm = [double[]]$tlm.Clone() }
            'Tj' { if ($k -ge 1 -and $ops[$k - 1] -is [hashtable]) { $tm = Pdf-Show $ops[$k - 1].B $tm $ctm $font $fs $tc $tw $th $runs } }
            "'" { $tlm = Pdf-Mul ([double[]]@(1, 0, 0, 1, 0, - $tl)) $tlm; $tm = [double[]]$tlm.Clone(); if ($k -ge 1 -and $ops[$k - 1] -is [hashtable]) { $tm = Pdf-Show $ops[$k - 1].B $tm $ctm $font $fs $tc $tw $th $runs } }
            '"' { if ($k -ge 3) { $tw = [double]$ops[$k - 3]; $tc = [double]$ops[$k - 2] }; $tlm = Pdf-Mul ([double[]]@(1, 0, 0, 1, 0, - $tl)) $tlm; $tm = [double[]]$tlm.Clone(); if ($k -ge 1 -and $ops[$k - 1] -is [hashtable]) { $tm = Pdf-Show $ops[$k - 1].B $tm $ctm $font $fs $tc $tw $th $runs } }
            'TJ' {
                if ($k -ge 1 -and $ops[$k - 1] -is [System.Collections.IList]) {
                    foreach ($el in $ops[$k - 1]) {
                        if ($el -is [hashtable]) { $tm = Pdf-Show $el.B $tm $ctm $font $fs $tc $tw $th $runs }
                        elseif ($el -is [double]) {
                            $adj = - $el / 1000.0 * $fs * $th
                            $tm = Pdf-Mul ([double[]]@(1, 0, 0, 1, $adj, 0)) $tm
                            if ($el -lt -180 -and $runs.Count -gt 0) { $runs[$runs.Count - 1][5] = $true }
                        }
                    }
                }
            }
            'Do' {
                if ($k -ge 1 -and $xobj -is [System.Collections.IDictionary] -and $ops[$k - 1] -is [string]) {
                    $nm = $ops[$k - 1].Substring(1)
                    if (([System.Collections.IDictionary]$xobj).Contains($nm) -and $xobj[$nm] -is [hashtable]) {
                        $xo = Pdf-Obj $doc $xobj[$nm].R
                        if ($xo -and (Pdf-DG $doc $xo.V 'Subtype') -eq '/Form') {
                            $mtx = Pdf-DG $doc $xo.V 'Matrix'; $m2 = [double[]](1, 0, 0, 1, 0, 0)
                            if ($mtx -and $mtx.Count -eq 6) { $m2 = [double[]]@((Pdf-R $doc $mtx[0]), (Pdf-R $doc $mtx[1]), (Pdf-R $doc $mtx[2]), (Pdf-R $doc $mtx[3]), (Pdf-R $doc $mtx[4]), (Pdf-R $doc $mtx[5])) }
                            $fres = Pdf-DG $doc $xo.V 'Resources'; if ($null -eq $fres) { $fres = $res }
                            Pdf-Interpret $doc (Pdf-Stream $doc $xo) $fres (Pdf-Mul $m2 $ctm) $runs ($depth + 1)
                        }
                    }
                }
            }
            'ID' { while ($i -lt $n -and $toks[$i].Value -cne 'EI') { $i++ }; $i++ }
        }
        $ops.Clear()
    }
}
function Pdf-Show([byte[]]$s, [double[]]$tm, [double[]]$ctm, $f, [double]$fs, [double]$tc, [double]$tw, [double]$th, $runs) {
    $trm = Pdf-Mul $tm $ctm
    $x0 = $trm[4]; $y0 = $trm[5]; $scale = [Math]::Sqrt($trm[0] * $trm[0] + $trm[1] * $trm[1])
    $sb = New-Object Text.StringBuilder
    $step = $f.CodeLen; $adv = 0.0
    $uni = $f.Uni; $enc = $f.Enc; $wmap = $f.W; $dw = $f.DW
    for ($i = 0; $i + $step -le $s.Length; $i += $step) {
        if ($step -eq 2) { $code = ([int]$s[$i] -shl 8) -bor $s[$i + 1] } else { $code = [int]$s[$i] }
        if ($null -ne $uni -and $uni.ContainsKey($code)) { [void]$sb.Append($uni[$code]) }
        elseif ($step -eq 1) { if ($null -ne $enc) { [void]$sb.Append($enc[$code]) } else { [void]$sb.Append([char]$code) } }
        if ($wmap.ContainsKey($code)) { $w = $wmap[$code] } elseif ($step -eq 2) { $w = $dw } else { $w = 500 }
        $sp = 0.0; if ($step -eq 1 -and $code -eq 32) { $sp = $tw }
        $adv += ($w / 1000.0 * $fs + $tc + $sp) * $th
    }
    $tm2 = Pdf-Mul ([double[]]@(1, 0, 0, 1, $adv, 0)) $tm
    $txt = $sb.ToString()
    if ($txt.Length -gt 0) {
        $x2 = ($tm2[4] * $ctm[0] + $tm2[5] * $ctm[2] + $ctm[4])
        $sz = $fs * $scale; if ($sz -lt 1) { $sz = 1 }
        $runs.Add([object[]]@($x0, $x2, $y0, $sz, $txt, $false))
    }
    return , $tm2
}

# ---------------- pages and lines
function Pdf-Pages($doc) {
    $res = NL
    $root = $null
    if ($doc.Trailer -and ([System.Collections.IDictionary]$doc.Trailer).Contains('Root')) { $root = Pdf-R $doc $doc.Trailer['Root'] }
    if ($root -is [System.Collections.IDictionary] -and ([System.Collections.IDictionary]$root).Contains('Pages')) { Pdf-Walk $doc (Pdf-R $doc $root['Pages']) $null $res 0 }
    if ($res.Count -eq 0) {
        foreach ($k in ($doc.Idx.Keys | Sort-Object)) { $o = Pdf-Obj $doc $k; if ($o -and $o.V -is [System.Collections.IDictionary] -and (Pdf-DG $doc $o.V 'Type') -eq '/Page') { $res.Add($o.V) } }
    }
    return , $res
}
function Pdf-Walk($doc, $node, $inh, $res, [int]$depth) {
    if (-not ($node -is [System.Collections.IDictionary]) -or $depth -gt 40) { return }
    $rs = $inh; if (([System.Collections.IDictionary]$node).Contains('Resources')) { $rs = $node['Resources'] }
    $kids = Pdf-DG $doc $node 'Kids'
    if ($null -ne $kids) { foreach ($k in $kids) { Pdf-Walk $doc (Pdf-R $doc $k) $rs $res ($depth + 1) } }
    else { if (-not ([System.Collections.IDictionary]$node).Contains('Resources') -and $null -ne $rs) { $node['Resources'] = $rs }; $res.Add($node) }
}
function Pdf-PageText($doc, $pd, [int]$index) {
    $runs = NL
    try {
        $ms = New-Object IO.MemoryStream
        $c = $pd['Contents']
        $cv = Pdf-R $doc $c
        if ($cv -is [System.Collections.IList]) { foreach ($x in $cv) { if ($x -is [hashtable]) { $b = Pdf-Stream $doc (Pdf-Obj $doc $x.R); if ($b) { $ms.Write($b, 0, $b.Length); $ms.WriteByte(10) } } } }
        elseif ($c -is [hashtable]) { $b = Pdf-Stream $doc (Pdf-Obj $doc $c.R); if ($b) { $ms.Write($b, 0, $b.Length) } }
        Pdf-Interpret $doc $ms.ToArray() (Pdf-R $doc $pd['Resources']) ([double[]](1, 0, 0, 1, 0, 0)) $runs 0
    }
    catch { $script:PdfErr = 'page ' + $index + ': ' + $_.Exception.Message + ' [Pdf.ps1 line ' + $_.InvocationInfo.ScriptLineNumber + ']' }
    return (Pdf-BuildPage $index $runs)
}
function Pdf-BuildPage([int]$index, $runs) {
    $sorted = @($runs | Where-Object { $_[4].Trim().Length -gt 0 } | Sort-Object @{ Expression = { $_[2] }; Descending = $true }, @{ Expression = { $_[0] } })
    $lines = NL
    foreach ($r in $sorted) {
        $target = $null
        $from = [Math]::Max(0, $lines.Count - 3)
        for ($li = $from; $li -lt $lines.Count; $li++) { $l0 = $lines[$li][0]; $tol = [Math]::Max(2.0, 0.35 * [Math]::Min($l0[3], $r[3])); if ([Math]::Abs($l0[2] - $r[2]) -le $tol) { $target = $lines[$li]; break } }
        if ($null -eq $target) { $target = NL; $lines.Add($target) }
        $target.Add($r)
    }
    $page = @{ Index = $index; Lines = (NL); Text = '' }
    $sbAll = New-Object Text.StringBuilder
    foreach ($l in $lines) {
        $ls = @($l | Sort-Object { $_[0] })
        $toks = NL; $cur = $null; $prevEnd = [double]::MinValue; $force = $false
        foreach ($r in $ls) {
            $t = $r[4]; $gap = $r[0] - $prevEnd; $sz = $r[3]
            if ($null -eq $cur -or $force -or $gap -gt 1.2 * $sz) { $cur = @{ X = $r[0]; X2 = $r[1]; T = $t.Trim() }; $toks.Add($cur) }
            elseif ($gap -gt 0.18 * $sz) { $cur.T = ($cur.T + ' ' + $t.Trim()).Trim(); $cur.X2 = $r[1] }
            else { $cur.T = ($cur.T + $t).Trim(); $cur.X2 = $r[1] }
            if ($r[1] -gt $prevEnd) { $prevEnd = $r[1] }
            $force = $r[5]
        }
        $split = NL
        foreach ($tk in $toks) {
            $parts = [regex]::Split($tk.T, '\s{2,}')
            if ($parts.Length -eq 1) { if ($tk.T.Length -gt 0) { $split.Add($tk) }; continue }
            $w = ($tk.X2 - $tk.X) / [Math]::Max(1, $tk.T.Length); $x = $tk.X
            foreach ($p in $parts) { if ($p.Length -gt 0) { $split.Add(@{ X = $x; X2 = $x + $w * $p.Length; T = $p }) }; $x += $w * ($p.Length + 2) }
        }
        if ($split.Count -eq 0) { continue }
        $txt = ($split | ForEach-Object { $_.T }) -join '  '
        $page.Lines.Add(@{ Y = $l[0][2]; Tokens = $split; Text = $txt })
        [void]$sbAll.AppendLine($txt)
    }
    $page.Text = $sbAll.ToString()
    return $page
}

# Extract text page by page. $stop: scriptblock taking the list of pages so far; returns $true to stop early.
function Pdf-Extract([byte[]]$bytes, [scriptblock]$stop) {
    $doc = Pdf-Open $bytes
    $pages = NL; $i = 0
    foreach ($pd in (Pdf-Pages $doc)) {
        $i++
        $pages.Add((Pdf-PageText $doc $pd $i))
        if ($stop -and (& $stop $pages)) { break }
    }
    return , $pages
}
