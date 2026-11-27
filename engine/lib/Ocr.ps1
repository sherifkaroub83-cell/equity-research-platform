# Optical character recognition for scanned PDF pages, using components built into Windows 10/11
# (Windows.Data.Pdf renders the page, Windows.Media.Ocr reads it). Nothing is installed.
$script:OcrReady = $null
function Ocr-Init {
    if ($null -ne $script:OcrReady) { return $script:OcrReady }
    $script:OcrReady = $false
    try {
        Add-Type -AssemblyName System.Runtime.WindowsRuntime
        $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
        $null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
        $null = [Windows.Data.Pdf.PdfPageRenderOptions, Windows.Data.Pdf, ContentType = WindowsRuntime]
        $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
        $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
        $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
        $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
        $ms = [System.WindowsRuntimeSystemExtensions].GetMethods()
        $script:AsTaskOp = $ms | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
        $script:AsTaskAct = $ms | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
        $lang = New-Object Windows.Globalization.Language 'en-US'
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) { $script:OcrEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang) }
        else { $script:OcrEngine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
        if ($null -eq $script:OcrEngine) { $script:OcrError = 'no OCR language available in Windows'; return $false }
        $script:OcrReady = $true
    }
    catch { $script:OcrError = $_.Exception.Message }
    return $script:OcrReady
}
function Ocr-Await($op, [Type]$t) { $task = $script:AsTaskOp.MakeGenericMethod($t).Invoke($null, @($op)); [void]$task.Wait(120000); return $task.Result }
function Ocr-AwaitAction($op) { $task = $script:AsTaskAct.Invoke($null, @($op)); [void]$task.Wait(120000) }
function Ocr-Open([string]$path) {
    $f = Ocr-Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    return (Ocr-Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($f)) ([Windows.Data.Pdf.PdfDocument]))
}
# returns a page in the same shape as Pdf-BuildPage (Index, Lines[Tokens{X,X2,T}, Text], Text) plus Ocr = $true
function Ocr-Page($pdf, [int]$index) {
    $pg = $pdf.GetPage([uint32]($index - 1))
    $st = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $opt = New-Object Windows.Data.Pdf.PdfPageRenderOptions
    $w = [Math]::Min([int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension, 3000)
    $opt.DestinationWidth = [uint32]$w
    Ocr-AwaitAction ($pg.RenderToStreamAsync($st, $opt))
    $dec = Ocr-Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($st)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Ocr-Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Ocr-Await ($script:OcrEngine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $words = NL
    foreach ($ln in $res.Lines) { foreach ($wd in $ln.Words) { $r = $wd.BoundingRect; $words.Add(@{ X = [double]$r.X; X2 = [double]($r.X + $r.Width); Y = [double]($r.Y + $r.Height / 2); H = [double]$r.Height; T = [string]$wd.Text }) } }
    try { $bmp.Dispose(); $st.Dispose(); $pg.Dispose() } catch { }
    # rebuild table rows: words whose vertical centres are close belong to the same row
    $rows = NL
    foreach ($wd in ($words | Sort-Object { $_.Y })) {
        $placed = $false
        if ($rows.Count -gt 0) { $last = $rows[$rows.Count - 1]; if ([Math]::Abs($wd.Y - $last.Y) -le [Math]::Max(4, 0.45 * [Math]::Max($wd.H, $last.H))) { $last.W.Add($wd); $placed = $true } }
        if (-not $placed) { $rows.Add(@{ Y = $wd.Y; H = $wd.H; W = (NL) }); $rows[$rows.Count - 1].W.Add($wd) }
    }
    $lines = NL
    foreach ($row in $rows) {
        $toks = NL; $prev = $null
        foreach ($wd in ($row.W | Sort-Object { $_.X })) {
            # join fragments of one label (small gaps); keep wide gaps (table columns) as separate tokens
            if ($null -ne $prev -and ($wd.X - $prev.X2) -lt (0.9 * $row.H) -and $prev.T -notmatch '^\(?[\d,.\-]+\)?$' -and $wd.T -notmatch '^\(?[\d,.\-]+\)?$') { $prev.T = $prev.T + ' ' + $wd.T; $prev.X2 = $wd.X2 }
            else { $prev = @{ X = $wd.X; X2 = $wd.X2; T = $wd.T }; $toks.Add($prev) }
        }
        $lines.Add(@{ Y = $row.Y; Tokens = $toks; Text = (($toks | ForEach-Object { $_.T }) -join '  '); Ocr = $true })
    }
    # column anchors: the header row that carries the most year labels (e.g. 2025 2024) gives the right edge of each amount column
    $best = $null; $bestN = 1
    foreach ($ln in ($lines | Select-Object -First 25)) { $ys = @($ln.Tokens | Where-Object { $_.T -match '^\(?(19|20)\d\d\)?[,.]?$' }); if ($ys.Count -gt $bestN) { $bestN = $ys.Count; $best = $ys } }
    $anchors = @(); if ($best) { $anchors = @($best | Sort-Object { $_.X2 } | ForEach-Object { [double]$_.X2 }) }
    foreach ($ln in $lines) { $ln['Anchors'] = $anchors }
    return @{ Index = $index; Lines = $lines; Text = (($lines | ForEach-Object { $_.Text }) -join "`n"); Ocr = $true; Anchors = $anchors }
}
