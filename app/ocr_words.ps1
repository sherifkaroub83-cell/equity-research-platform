# OCR selected PDF pages with the OCR built into Windows 10/11 and print word boxes as JSON.
# Usage: powershell -File ocr_words.ps1 <pdfPath> <pages comma-separated, 1-based> [lang]
param([string]$Path, [string]$Pages, [string]$Lang = 'en-US')
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Data.Pdf.PdfPageRenderOptions, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$ms = [System.WindowsRuntimeSystemExtensions].GetMethods()
$AsTaskOp = $ms | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$AsTaskAct = $ms | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Await($op, [Type]$t) { $task = $AsTaskOp.MakeGenericMethod($t).Invoke($null, @($op)); [void]$task.Wait(120000); return $task.Result }
function AwaitAction($op) { $task = $AsTaskAct.Invoke($null, @($op)); [void]$task.Wait(120000) }
$l = New-Object Windows.Globalization.Language $Lang
if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($l)) { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($l) } else { $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
if ($null -eq $engine) { Write-Output '{"error":"no OCR language available"}'; exit 2 }
$f = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync((Resolve-Path $Path).Path)) ([Windows.Storage.StorageFile])
$out = @()
if ($Path -match '\.png$') {
    # image mode: a page already rendered (and contrast-enhanced) by the caller
    $null = [Windows.Storage.FileAccessMode, Windows.Storage, ContentType = WindowsRuntime]
    $stream = Await ($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $words = @()
    foreach ($ln in $res.Lines) { foreach ($wd in $ln.Words) { $r = $wd.BoundingRect; $words += @{ x = [math]::Round($r.X, 1); y = [math]::Round($r.Y, 1); w = [math]::Round($r.Width, 1); h = [math]::Round($r.Height, 1); t = [string]$wd.Text } } }
    $out += @{ page = [int]$Pages; width = $bmp.PixelWidth; height = $bmp.PixelHeight; words = $words }
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Write-Output (ConvertTo-Json -InputObject @{ pages = $out } -Depth 6 -Compress)
    exit 0
}
$pdf = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($f)) ([Windows.Data.Pdf.PdfDocument])
foreach ($p in ($Pages -split ',')) {
    $i = [int]$p
    if ($i -lt 1 -or $i -gt $pdf.PageCount) { continue }
    $pg = $pdf.GetPage([uint32]($i - 1))
    $st = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $opt = New-Object Windows.Data.Pdf.PdfPageRenderOptions
    $w = [Math]::Min([int][Windows.Media.Ocr.OcrEngine]::MaxImageDimension, 3000)
    $opt.DestinationWidth = [uint32]$w
    AwaitAction ($pg.RenderToStreamAsync($st, $opt))
    $dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($st)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
    $words = @()
    foreach ($ln in $res.Lines) { foreach ($wd in $ln.Words) { $r = $wd.BoundingRect; $words += @{ x = [math]::Round($r.X, 1); y = [math]::Round($r.Y, 1); w = [math]::Round($r.Width, 1); h = [math]::Round($r.Height, 1); t = [string]$wd.Text } } }
    $out += @{ page = $i; width = $bmp.PixelWidth; height = $bmp.PixelHeight; words = $words }
    try { $bmp.Dispose(); $st.Dispose(); $pg.Dispose() } catch { }
}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Output (ConvertTo-Json -InputObject @{ pages = $out } -Depth 6 -Compress)
