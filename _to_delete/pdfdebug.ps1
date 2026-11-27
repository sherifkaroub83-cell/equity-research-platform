$ErrorActionPreference='Stop'
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
foreach ($lib in 'Core','Pdf') { . (Join-Path (Join-Path $here 'lib') ($lib + '.ps1')) }
$f = Join-Path (Split-Path -Parent $here) 'data\docs\AE-DU\FY_2025_d1f50ca3ba6f.pdf'
$doc = Pdf-Open ([IO.File]::ReadAllBytes($f))
"key: " + (($doc.Key | ForEach-Object { $_.ToString('x2') }) -join '') + " enc=$($doc.Enc) aes=$($doc.Aes) encobj=$($doc.EncObj)"
$tr=$doc.Trailer; $ids = Pdf-DG $doc $tr 'ID'; "ids type: $($ids.GetType().FullName) count $($ids.Count) el0 type: $($ids[0].GetType().FullName)"
$e = Pdf-R $doc $tr['Encrypt']; $O=(Pdf-DG $doc $e 'O'); "O type $($O.GetType().FullName) S type $($O.S.GetType().FullName) len $($O.S.Length)"
"P raw: $(Pdf-DG $doc $e 'P') R: $(Pdf-DG $doc $e 'R')"
$o = Pdf-Obj $doc 12959
$raw = New-Object byte[] $o.L; [Buffer]::BlockCopy($doc.Bytes, $o.S, $raw, 0, $raw.Length)
"raw0: " + $raw[0].ToString('x2') + $raw[1].ToString('x2')
$d = Pdf-Decrypt $doc $raw 12959 0; "dec0: " + $d[0].ToString('x2') + $d[1].ToString('x2') + " len $($d.Length)"
$z = Pdf-Inflate $d; "inflated: $($z.Length)"
