@echo off
chcp 65001 >nul
title KI-Slicer Installer
set "KIS_SELF=%~f0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$f=[Environment]::GetEnvironmentVariable('KIS_SELF'); $s=[IO.File]::ReadAllText($f,[Text.Encoding]::UTF8); $i=$s.LastIndexOf('#==POWERSHELL==#'); iex $s.Substring($i)"
exit /b %errorlevel%
#==POWERSHELL==#
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Repo   = 'JulianFFL/Test123'
$Branch = 'ki-slicer'
$Inst   = Join-Path $env:LOCALAPPDATA 'KI-Slicer'
$AppDir = Join-Path $Inst 'app'
$Venv   = Join-Path $Inst 'venv'
$Data   = Join-Path $Inst 'data'

function Step($t) { Write-Host ''; Write-Host "==> $t" -ForegroundColor Cyan }
function Ok($t)   { Write-Host "    $t" -ForegroundColor Green }
function Info($t) { Write-Host "    $t" -ForegroundColor Gray }
function Warn($t) { Write-Host "    $t" -ForegroundColor Yellow }
function Write-Utf8($path, $text) { [IO.File]::WriteAllText($path, $text, (New-Object Text.UTF8Encoding $false)) }
function Run([string]$exe, [string[]]$argv) {
    # Native Programme ohne PowerShell-Fehlerumwandlung von stderr ausfuehren
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & $exe @argv | Out-Host
    $code = $LASTEXITCODE
    $ErrorActionPreference = $old
    return $code
}
function Stop-KISlicer {
    $procs = @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
        try { $_.Path -and $_.Path.StartsWith($Inst, [StringComparison]::OrdinalIgnoreCase) } catch { $false } })
    foreach ($pr in $procs) { try { Stop-Process -Id $pr.Id -Force -ErrorAction SilentlyContinue } catch {} }
    if ($procs.Count) { Start-Sleep 2 }
}
function HasWinget { [bool](Get-Command winget -ErrorAction SilentlyContinue) }

function Find-Python {
    foreach ($v in @('3.12', '3.13', '3.11')) {
        try {
            $p = & py "-$v" -c "import sys;print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() }
        } catch {}
    }
    foreach ($d in @('Python312', 'Python313', 'Python311')) {
        $p = Join-Path $env:LOCALAPPDATA "Programs\Python\$d\python.exe"
        if (Test-Path $p) { return $p }
        $p = Join-Path $env:ProgramFiles "$d\python.exe"
        if (Test-Path $p) { return $p }
    }
    $c = Get-Command python -ErrorAction SilentlyContinue
    if ($c -and $c.Source -notmatch 'WindowsApps') {
        $ver = & $c.Source -c "import sys;print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($ver -in @('3.11', '3.12', '3.13')) { return $c.Source }
    }
    return $null
}

function Find-Orca {
    $cands = @(
        (Join-Path $env:ProgramFiles 'OrcaSlicer\orca-slicer.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\OrcaSlicer\orca-slicer.exe')
    )
    $keys = @('HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*',
              'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*',
              'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*')
    foreach ($k in $keys) {
        foreach ($e in @(Get-ItemProperty $k -ErrorAction SilentlyContinue)) {
            if ("$($e.DisplayName)" -notlike 'OrcaSlicer*') { continue }
            if ($e.InstallLocation) { $cands += (Join-Path $e.InstallLocation 'orca-slicer.exe') }
            if ($e.DisplayIcon) { $cands += (("$($e.DisplayIcon)" -replace '"', '') -replace ',\d+$', '') }
        }
    }
    foreach ($c in $cands) { if ($c -and (Test-Path $c) -and $c -like '*orca-slicer.exe') { return $c } }
    return $null
}

try {
    Write-Host ''
    Write-Host '  KI-Slicer Installer' -ForegroundColor Green
    Write-Host '  -------------------'
    Info "Ziel: $Inst"

    # laufende Instanz beenden (erst freundlich, dann hart: alle Python-Prozesse aus dem KI-Slicer-Ordner)
    try { Invoke-WebRequest -UseBasicParsing -Method Post -TimeoutSec 2 'http://localhost:8765/api/shutdown' | Out-Null; Start-Sleep 2 } catch {}
    Stop-KISlicer

    # ---------------------------------------------------------------- Python
    Step 'Python pruefen'
    $py = Find-Python
    if (-not $py) {
        Info 'Python 3.12 wird installiert (einmalig) ...'
        $done = $false
        if (HasWinget) {
            Run 'winget' @('install', '-e', '--id', 'Python.Python.3.12', '--scope', 'user', '--silent', '--accept-package-agreements', '--accept-source-agreements') | Out-Null
            $py = Find-Python; $done = [bool]$py
        }
        if (-not $done) {
            $exe = Join-Path $env:TEMP 'python-3.12-installer.exe'
            Info 'Lade Python von python.org ...'
            Invoke-WebRequest -UseBasicParsing 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $exe
            Start-Process $exe -ArgumentList '/quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1' -Wait
            $py = Find-Python
        }
        if (-not $py) { throw 'Python konnte nicht installiert werden. Bitte Python 3.12 von python.org installieren und den Installer erneut starten.' }
    }
    Ok "Python: $py"

    # ---------------------------------------------------------------- OrcaSlicer
    Step 'OrcaSlicer pruefen'
    $orca = Find-Orca
    if (-not $orca) {
        if (HasWinget) {
            Info 'OrcaSlicer wird installiert (Windows fragt evtl. nach Erlaubnis) ...'
            Run 'winget' @('install', '-e', '--id', 'SoftFever.OrcaSlicer', '--silent', '--accept-package-agreements', '--accept-source-agreements') | Out-Null
            $orca = Find-Orca
        }
    }
    if ($orca) { Ok "OrcaSlicer: $orca" } else { Warn 'OrcaSlicer nicht gefunden. Bitte von orcaslicer.com installieren; den Pfad kannst du spaeter im KI-Slicer unter Einstellungen eintragen.' }

    # ---------------------------------------------------------------- Programm laden
    Step 'KI-Slicer herunterladen'
    $zip = Join-Path $env:TEMP "ki-slicer-$([guid]::NewGuid().ToString('N')).zip"
    Invoke-WebRequest -UseBasicParsing "https://codeload.github.com/$Repo/zip/refs/heads/$Branch" -OutFile $zip
    $tmp = Join-Path $env:TEMP "ki-slicer-extract-$([guid]::NewGuid().ToString('N'))"
    Expand-Archive -Path $zip -DestinationPath $tmp -Force
    $src = Get-ChildItem $tmp | Select-Object -First 1
    New-Item -ItemType Directory -Force -Path $Inst, $Data | Out-Null
    $replaced = $false
    if (Test-Path $AppDir) {
        for ($try = 0; $try -lt 3 -and -not $replaced; $try++) {
            try { Remove-Item $AppDir -Recurse -Force -ErrorAction Stop; $replaced = $true }
            catch { Stop-KISlicer; Start-Sleep 2 }
        }
    } else { $replaced = $true }
    if ($replaced) {
        Copy-Item $src.FullName $AppDir -Recurse
    } else {
        # Ordner ist noch in Benutzung (z.B. offenes Explorer-Fenster): Dateien einfach drueberkopieren
        Warn 'Programmordner ist noch geoeffnet, Dateien werden ueberschrieben.'
        Copy-Item (Join-Path $src.FullName '*') $AppDir -Recurse -Force
    }
    Remove-Item $tmp -Recurse -Force; Remove-Item $zip -Force
    $ver = (Get-Content (Join-Path $AppDir 'VERSION')).Trim()
    Ok "Version $ver"

    # ---------------------------------------------------------------- Pakete
    Step 'Programmumgebung einrichten (beim ersten Mal ein paar Minuten)'
    $vpy = Join-Path $Venv 'Scripts\python.exe'
    if (-not (Test-Path $vpy)) { if (Run $py @('-m', 'venv', $Venv)) { throw 'venv konnte nicht angelegt werden' } }
    Run $vpy @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '--upgrade', 'pip') | Out-Null
    if (Run $vpy @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', (Join-Path $AppDir 'requirements.txt'))) {
        throw 'Pakete konnten nicht installiert werden (siehe oben).'
    }
    Ok 'Pakete installiert'

    # Einstellungen + Versionsstand merken
    $setFile = Join-Path $Data 'settings.json'
    $set = @{}
    if (Test-Path $setFile) { (Get-Content $setFile -Raw | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $set[$_.Name] = $_.Value } }
    if ($orca -and -not $set['orca_path']) { $set['orca_path'] = $orca }
    Write-Utf8 $setFile ($set | ConvertTo-Json)
    Write-Utf8 (Join-Path $Data 'installed.json') (@{ version = $ver } | ConvertTo-Json)

    # ---------------------------------------------------------------- Verknuepfungen
    Step 'Desktop-Symbol anlegen'
    $pyw = Join-Path $Venv 'Scripts\pythonw.exe'
    $ws = New-Object -ComObject WScript.Shell
    $targets = @(
        (Join-Path ([Environment]::GetFolderPath('Desktop')) 'KI-Slicer.lnk'),
        (Join-Path ([Environment]::GetFolderPath('Programs')) 'KI-Slicer.lnk')
    )
    foreach ($t in $targets) {
        $l = $ws.CreateShortcut($t)
        $l.TargetPath = $pyw
        $l.Arguments = "`"$(Join-Path $AppDir 'launcher.pyw')`""
        $l.WorkingDirectory = $AppDir
        $l.IconLocation = (Join-Path $AppDir 'static\icon.ico')
        $l.Description = 'KI-Slicer'
        $l.Save()
    }
    # Deinstallation
    $un = @"
@echo off
chcp 65001 >nul
echo KI-Slicer wird entfernt ...
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -Method Post -TimeoutSec 2 http://localhost:8765/api/shutdown | Out-Null } catch {}"
timeout /t 2 >nul
del "$($targets[0])" 2>nul
del "$($targets[1])" 2>nul
cd /d "%TEMP%"
rmdir /s /q "$Inst"
echo Fertig.
pause
"@
    Write-Utf8 (Join-Path $Inst 'Deinstallieren.bat') ($un -replace "`r?`n", "`r`n")
    Ok 'Symbol "KI-Slicer" liegt auf dem Desktop'

    Step 'Starte den KI-Slicer ...'
    Start-Process -FilePath $pyw -ArgumentList "`"$(Join-Path $AppDir 'launcher.pyw')`" --no-update" -WorkingDirectory $AppDir
    Write-Host ''
    Write-Host '  Fertig! Der Browser oeffnet sich gleich.' -ForegroundColor Green
    Write-Host '  Ab jetzt einfach das Desktop-Symbol "KI-Slicer" benutzen.'
    Start-Sleep 6
    exit 0
}
catch {
    Write-Host ''
    Write-Host "  FEHLER: $($_.Exception.Message)" -ForegroundColor Red
    Write-Host '  Mach einen Screenshot von diesem Fenster und schick ihn an Claude.'
    Read-Host '  Enter zum Schliessen'
    exit 1
}
