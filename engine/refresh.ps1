# Equity Research Platform - refresh engine entry point (Windows PowerShell 5.1)
#   refresh.ps1                      -> opens the Refresh Center window
#   refresh.ps1 markets [EG,SA,AE,US] -> refresh company lists
#   refresh.ps1 company <issuerId> .. -> check companies for new financials
#   refresh.ps1 tracked               -> check all tracked companies
#   refresh.ps1 all                   -> lists + tracked companies
#   refresh.ps1 build                 -> rebuild data\dashboard\START-HERE.html from stored data
param([Parameter(Position = 0)][string]$Command = '', [Parameter(Position = 1, ValueFromRemainingArguments = $true)][string[]]$Args2 = @(), [switch]$KeepOpen)
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $here
foreach ($lib in 'Core', 'Rosters', 'Pdf', 'Ocr', 'Extract', 'Build') { . (Join-Path (Join-Path $here 'lib') ($lib + '.ps1')) }
InitStore $root
try { $s = Cfg 'settings.json'; if (GS $s 'secUserAgent') { $script:SecUA = GS $s 'secUserAgent' } } catch { }
$out = { param($m) Write-Host $m }

function Op-Markets([string[]]$countries) {
    $run = NewRun 'refresh company lists' ($countries -join ',') $out
    foreach ($c in $countries) { try { Refresh-Market $run $c } catch { RLog $run ('Unexpected error for ' + $c + ': ' + $_.Exception.Message + ' [line ' + $_.InvocationInfo.ScriptLineNumber + ']') } }
    RSave $run; Build-Dashboard $out
}
function Op-Companies([string[]]$ids, [string]$label) {
    if (-not $label) { $label = $ids -join ',' }
    $run = NewRun 'check for new financials' $label $out
    foreach ($id in $ids) { try { Check-Issuer $run $id } catch { RLog $run ('Unexpected error for ' + $id + ': ' + $_.Exception.Message + ' [line ' + $_.InvocationInfo.ScriptLineNumber + ']') } }
    RSave $run; Build-Dashboard $out
}
function Tracked { $r = @(); foreach ($x in (ToList (G (Cfg 'tracked.json') 'issuers'))) { $r += [string]$x }; return , $r }

function Show-Center {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    [System.Windows.Forms.Application]::EnableVisualStyles()
    $form = New-Object System.Windows.Forms.Form
    $form.Text = 'Equity Research - Refresh Center'; $form.Width = 920; $form.Height = 800; $form.StartPosition = 'CenterScreen'; $form.Font = New-Object System.Drawing.Font('Segoe UI', 9.5)
    $title = New-Object System.Windows.Forms.Label; $title.Text = 'Refresh Center'; $title.Font = New-Object System.Drawing.Font('Segoe UI Semibold', 15); $title.Left = 16; $title.Top = 10; $title.AutoSize = $true
    $sub = New-Object System.Windows.Forms.Label; $sub.Text = 'Checks the official sources, stores results in this folder and rebuilds START-HERE.html. Each job opens a progress window.'; $sub.Left = 18; $sub.Top = 44; $sub.AutoSize = $true; $sub.ForeColor = 'DimGray'
    $g1 = New-Object System.Windows.Forms.GroupBox; $g1.Text = '1 - Refresh company lists'; $g1.Left = 16; $g1.Top = 72; $g1.Width = 400; $g1.Height = 160
    $names = @('Egypt - EGX', 'Saudi Arabia - Main Market + Nomu', 'UAE - DFM + Nasdaq Dubai (ADX: no permitted source)', 'USA - Nasdaq, NYSE, NYSE American'); $codes = @('EG', 'SA', 'AE', 'US'); $cbs = @()
    for ($i = 0; $i -lt 4; $i++) { $cb = New-Object System.Windows.Forms.CheckBox; $cb.Text = $names[$i]; $cb.Left = 12; $cb.Top = 22 + $i * 24; $cb.Width = 380; $cb.Checked = $true; $g1.Controls.Add($cb); $cbs += $cb }
    $bMarkets = New-Object System.Windows.Forms.Button; $bMarkets.Text = 'Refresh selected company lists'; $bMarkets.Left = 12; $bMarkets.Top = 122; $bMarkets.Width = 240; $bMarkets.Height = 28; $g1.Controls.Add($bMarkets)
    $g2 = New-Object System.Windows.Forms.GroupBox; $g2.Text = '2 - Check a company for new financials'; $g2.Left = 430; $g2.Top = 72; $g2.Width = 456; $g2.Height = 300
    $search = New-Object System.Windows.Forms.TextBox; $search.Left = 12; $search.Top = 24; $search.Width = 430
    $hint = New-Object System.Windows.Forms.Label; $hint.Text = 'Type a ticker, name or ISIN (e.g. 7030, DU, VZ, Telecom). Empty = tracked companies.'; $hint.Left = 12; $hint.Top = 50; $hint.AutoSize = $true; $hint.ForeColor = 'DimGray'
    $list = New-Object System.Windows.Forms.ListBox; $list.Left = 12; $list.Top = 72; $list.Width = 430; $list.Height = 180
    $bCompany = New-Object System.Windows.Forms.Button; $bCompany.Text = 'Check selected company'; $bCompany.Left = 12; $bCompany.Top = 260; $bCompany.Width = 200; $bCompany.Height = 28
    $bTracked = New-Object System.Windows.Forms.Button; $bTracked.Text = 'Check all tracked companies'; $bTracked.Left = 222; $bTracked.Top = 260; $bTracked.Width = 220; $bTracked.Height = 28
    $g2.Controls.AddRange(@($search, $hint, $list, $bCompany, $bTracked))
    $g3 = New-Object System.Windows.Forms.GroupBox; $g3.Text = '3 - Dashboard'; $g3.Left = 16; $g3.Top = 242; $g3.Width = 400; $g3.Height = 130
    $bBuild = New-Object System.Windows.Forms.Button; $bBuild.Text = 'Rebuild dashboard from stored data'; $bBuild.Left = 12; $bBuild.Top = 26; $bBuild.Width = 280; $bBuild.Height = 28
    $bOpen = New-Object System.Windows.Forms.Button; $bOpen.Text = 'Open START-HERE.html'; $bOpen.Left = 12; $bOpen.Top = 62; $bOpen.Width = 280; $bOpen.Height = 28
    $stat = New-Object System.Windows.Forms.Label; $stat.Left = 12; $stat.Top = 98; $stat.Width = 380; $stat.ForeColor = 'DimGray'
    $g3.Controls.AddRange(@($bBuild, $bOpen, $stat))
    $logBox = New-Object System.Windows.Forms.TextBox; $logBox.Left = 16; $logBox.Top = 520; $logBox.Width = 870; $logBox.Height = 220; $logBox.Multiline = $true; $logBox.ScrollBars = 'Vertical'; $logBox.ReadOnly = $true; $logBox.Font = New-Object System.Drawing.Font('Consolas', 9); $logBox.BackColor = 'White'
    $g4 = New-Object System.Windows.Forms.GroupBox; $g4.Text = '4 - Saudi Exchange and EGX block scripted downloads: get their pages through your browser'; $g4.Left = 16; $g4.Top = 382; $g4.Width = 870; $g4.Height = 130
    $h4 = New-Object System.Windows.Forms.Label; $h4.Text = 'Open a page below in your browser, press Ctrl+S and save it (Downloads is fine), then click Import. Data stays labelled "browser-assisted import".'; $h4.Left = 12; $h4.Top = 22; $h4.AutoSize = $true; $h4.ForeColor = 'DimGray'
    $bOpenSA = New-Object System.Windows.Forms.Button; $bOpenSA.Text = 'Open Saudi company list'; $bOpenSA.Left = 12; $bOpenSA.Top = 48; $bOpenSA.Width = 200; $bOpenSA.Height = 28
    $bOpenEG = New-Object System.Windows.Forms.Button; $bOpenEG.Text = 'Open EGX list (English)'; $bOpenEG.Left = 220; $bOpenEG.Top = 48; $bOpenEG.Width = 200; $bOpenEG.Height = 28
    $bOpenEGA = New-Object System.Windows.Forms.Button; $bOpenEGA.Text = 'Open EGX list (Arabic)'; $bOpenEGA.Left = 428; $bOpenEGA.Top = 48; $bOpenEGA.Width = 200; $bOpenEGA.Height = 28
    $bOpenProf = New-Object System.Windows.Forms.Button; $bOpenProf.Text = 'Open Saudi profile of selected company'; $bOpenProf.Left = 12; $bOpenProf.Top = 84; $bOpenProf.Width = 300; $bOpenProf.Height = 28
    $bImport = New-Object System.Windows.Forms.Button; $bImport.Text = 'Import pages saved from browser'; $bImport.Left = 636; $bImport.Top = 48; $bImport.Width = 220; $bImport.Height = 64
    $g4.Controls.AddRange(@($h4, $bOpenSA, $bOpenEG, $bOpenEGA, $bOpenProf, $bImport))
    $form.Controls.AddRange(@($title, $sub, $g1, $g2, $g3, $g4, $logBox))
    $bOpenSA.Add_Click({ Start-Process 'https://www.saudiexchange.sa/wps/portal/saudiexchange?locale=en'; & $append 'Opened saudiexchange.sa (the list only loads after the site has opened once in your browser) ...'; Start-Sleep -Seconds 8; Start-Process 'https://www.saudiexchange.sa/tadawul.eportal.theme.helper/ThemeSearchUtilityServlet'; & $append 'Opened the Saudi company list (a page of raw data): save it with Ctrl+S, then click Import. If it shows Access Denied, wait for the home page to finish loading and click the button again.' })
    $bOpenEG.Add_Click({ Start-Process 'https://www.egx.com.eg/en/ListedStocks.aspx'; & $append 'Opened the EGX list (English): wait for the table, save with Ctrl+S, then click Import.' })
    $bOpenEGA.Add_Click({ Start-Process 'https://www.egx.com.eg/ar/ListedStocks.aspx'; & $append 'Opened the EGX list (Arabic): save with Ctrl+S, then click Import.' })
    $bOpenProf.Add_Click({
        if ($list.SelectedIndex -lt 0) { [System.Windows.Forms.MessageBox]::Show('Select a Saudi company in the list (section 2) first.', 'Refresh Center') | Out-Null; return }
        $it = $script:shown[$list.SelectedIndex]; if (-not $it[1].StartsWith('SA-')) { [System.Windows.Forms.MessageBox]::Show('The selected company is not a Saudi Exchange listing.', 'Refresh Center') | Out-Null; return }
        Start-Process ($script:TadawulProfileBase + $it[1].Substring(3)); & $append ('Opened the Saudi Exchange profile of ' + $it[0] + ': save with Ctrl+S, then click Import.') })
    $bImport.Add_Click({ & $startJob 'import pages saved from browser' 'import' })
    $script:index = NL; $script:shown = NL
    $append = { param($m) $logBox.AppendText((Get-Date).ToString('HH:mm:ss') + '  ' + $m + [Environment]::NewLine) }
    $loadIndex = {
        $script:index.Clear()
        foreach ($v in $script:Venues) {
            $doc = SLoadD ('listings/' + $v.Id + '.json')
            foreach ($r in (ToList (G $doc 'records'))) {
                $tk = GS $r 'ticker'; if (-not $tk) { $tk = GS $r 'isin' }
                $disp = $tk + ' - ' + (GS $r 'name') + ' - ' + $v.Short
                $script:index.Add(@($disp, (GS $r 'issuerId'), ($disp + ' ' + (GS $r 'isin') + ' ' + (GS $r 'nameAr')).ToLowerInvariant()))
            }
        }
        $reg = Cfg 'issuer-sources.json'
        foreach ($k in $reg.Keys) { $have = $false; foreach ($x in $script:index) { if ($x[1] -eq $k) { $have = $true; break } }; if (-not $have) { $script:index.Add(@(($k + ' - ' + (GS $reg[$k] 'name')), $k, ($k + ' ' + (GS $reg[$k] 'name')).ToLowerInvariant())) } }
        $stat.Text = '' + $script:index.Count + ' listings in the local directory'
    }
    $filter = {
        $q = $search.Text.Trim().ToLowerInvariant(); $tr = Tracked
        $script:shown.Clear(); $list.BeginUpdate(); $list.Items.Clear()
        foreach ($x in $script:index) {
            if ($script:shown.Count -ge 200) { break }
            if (($q.Length -eq 0 -and ($tr -contains $x[1])) -or ($q.Length -gt 0 -and $x[2].Contains($q))) { $script:shown.Add($x); [void]$list.Items.Add($x[0]) }
        }
        $list.EndUpdate()
    }
    $script:job = $null
    $startJob = {
        param([string]$label, [string]$cmdArgs)
        if ($script:job -and -not $script:job.HasExited) { [System.Windows.Forms.MessageBox]::Show('A refresh is already running. Wait for its window to finish.', 'Refresh Center') | Out-Null; return }
        & $append ('Started: ' + $label + ' (progress in the separate window)')
        $psArgs = '-NoProfile -ExecutionPolicy RemoteSigned -File "' + (Join-Path $here 'refresh.ps1') + '" ' + $cmdArgs + ' -KeepOpen'
        $script:job = Start-Process -FilePath 'powershell.exe' -ArgumentList $psArgs -PassThru
        $timer.Start()
    }
    $timer = New-Object System.Windows.Forms.Timer; $timer.Interval = 1500
    $timer.Add_Tick({ if ($script:job -and $script:job.HasExited) { $timer.Stop(); & $append ('Finished (exit code ' + $script:job.ExitCode + '). Refresh START-HERE.html in your browser to see the result.'); & $loadIndex; & $filter } })
    $bMarkets.Add_Click({ $sel = @(); for ($i = 0; $i -lt 4; $i++) { if ($cbs[$i].Checked) { $sel += $codes[$i] } }; if ($sel.Count -eq 0) { return }; & $startJob ('refresh company lists: ' + ($sel -join ', ')) ('markets ' + ($sel -join ',')) })
    $bCompany.Add_Click({ if ($list.SelectedIndex -lt 0) { [System.Windows.Forms.MessageBox]::Show('Search for a company and select it in the list first.', 'Refresh Center') | Out-Null; return }; $it = $script:shown[$list.SelectedIndex]; & $startJob ('check ' + $it[0]) ('company ' + $it[1]) })
    $bTracked.Add_Click({ & $startJob 'check all tracked companies' 'tracked' })
    $bBuild.Add_Click({ & $startJob 'rebuild dashboard' 'build' })
    $bOpen.Add_Click({ Start-Process (Join-Path $root 'data\dashboard\START-HERE.html') })
    $search.Add_TextChanged({ & $filter })
    & $loadIndex; & $filter
    & $append ('Ready. Data folder: ' + $script:Data)
    $st = SLoadD 'status.json'; & $append ('Sources checked so far: ' + $st.Count)
    [void]$form.ShowDialog()
}

$code = 0
try {
    switch ($Command.ToLowerInvariant()) {
        '' { Show-Center }
        'markets' { if ($Args2.Count -gt 0) { $c = ($Args2 -join ',').Split(',') | Where-Object { $_ } } else { $c = $script:Countries }; Op-Markets @($c) }
        'company' { Op-Companies @($Args2) $null }
        'tracked' { Op-Companies (Tracked) 'all tracked companies' }
        'all' { Op-Markets $script:Countries; Op-Companies (Tracked) 'all tracked companies' }
        'build' { Build-Dashboard $out }
        'import' {
            Op-Markets @('SA', 'EG')
            $ids = NL; foreach ($x in (Tracked)) { if ($x.StartsWith('SA-')) { $ids.Add($x) } }
            foreach ($fi in (Saved-Pages)) { try { $t = [IO.File]::ReadAllText($fi.FullName) } catch { continue }; if ($t.Contains('Attributable to Shareholders of the Issuer')) { $m = [regex]::Match($t, 'companySymbol=(\d{4})'); if ($m.Success -and -not $ids.Contains('SA-' + $m.Groups[1].Value)) { $ids.Add('SA-' + $m.Groups[1].Value) } } }
            if ($ids.Count -gt 0) { Op-Companies @($ids) 'Saudi companies (browser-assisted import)' }
        }
        default { Write-Host 'Usage: refresh.ps1 [markets EG,SA,AE,US | company <issuerId> | tracked | all | import | build]'; $code = 2 }
    }
}
catch { Write-Host ('ERROR: ' + $_.Exception.Message + ' [line ' + $_.InvocationInfo.ScriptLineNumber + ' in ' + $_.InvocationInfo.ScriptName + ']') -ForegroundColor Red; $code = 1 }
if ($KeepOpen -and $Command) { Write-Host ''; Write-Host 'Finished. This window closes in 60 seconds.'; Start-Sleep -Seconds 60 }
exit $code
