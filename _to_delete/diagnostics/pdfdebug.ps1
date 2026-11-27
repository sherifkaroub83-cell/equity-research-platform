$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
foreach ($lib in 'Core','Pdf','Ocr') { . (Join-Path (Join-Path $here 'lib') ($lib + '.ps1')) }
$f = Join-Path (Split-Path -Parent $here) 'data\docs\EG-EGS48031C016\FY_2025_c29ed47beb08.pdf'
"init: $(Ocr-Init) $script:OcrError max $([Windows.Media.Ocr.OcrEngine]::MaxImageDimension) lang $($script:OcrEngine.RecognizerLanguage.LanguageTag)"
$d = Ocr-Open $f
$p = Ocr-Page $d 8
foreach ($ln in $p.Lines) { (($ln.Tokens | ForEach-Object { '[' + [int]$_.X + ']' + $_.T }) -join ' ') }
