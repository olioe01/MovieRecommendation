# Filmajánló – egysoros telepítő Windowsra.
#
# Használat (PowerShellben, rendszergazdai jog NEM kell):
#   irm https://raw.githubusercontent.com/olioe01/MovieRecommendation/main/install.ps1 | iex
#
# Mit csinál?
#   1. Ha nincs megfelelő Python (3.10–3.13), telepíti a Python 3.12-t a felhasználónak (winget vagy python.org).
#   2. Letölti a programot a GitHubról (Git nem kell) ide: %LOCALAPPDATA%\Filmajanlo
#   3. Létrehozza a saját Python-környezetét, telepíti a csomagokat (CPU-s PyTorch) és az MI-modellt.
#   4. Asztali és Start menü ikont készít („Filmajánló”), majd elindítja a programot a böngészőben.
# Újrafuttatva frissít: a beállítások (.env) és az adatok (data\) megmaradnak.

# Külső programok (pip, python) figyelmeztetései ne állítsák le a szkriptet (PowerShell 5.1);
# a hibákat a kilépési kódokból és a parancsmagok -ErrorAction Stop kapcsolójából ismerjük fel.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$Repo = 'olioe01/MovieRecommendation'
$Branch = 'main'
$AppDir = if ($env:FILMAJANLO_DIR) { $env:FILMAJANLO_DIR } else { Join-Path $env:LOCALAPPDATA 'Filmajanlo' }
$PythonVersion = '3.12.8'

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host "    $Text" -ForegroundColor Green }

function Test-PythonCommand([string[]]$Command) {
    try {
        $exe = $Command[0]
        if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
        $extra = @()
        if ($Command.Length -gt 1) { $extra = $Command[1..($Command.Length - 1)] }
        $version = & $exe @extra -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0 -or -not $version) { return $false }
        $parts = "$version".Trim().Split('.')
        return ([int]$parts[0] -eq 3 -and [int]$parts[1] -ge 10 -and [int]$parts[1] -le 13)
    } catch { return $false }
}

function Find-Python {
    $candidates = @(
        @('py', '-3.12'), @('py', '-3.11'), @('py', '-3.13'), @('py', '-3.10'), @('python'),
        @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-PythonCommand $candidate) { return ,$candidate }
    }
    return $null
}

function Update-PathFromRegistry {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user"
}

function Install-Python {
    Write-Step "Python $PythonVersion telepítése (csak erre a felhasználóra)…"
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($winget) {
        & winget install -e --id Python.Python.3.12 --scope user --silent `
            --accept-package-agreements --accept-source-agreements | Out-Null
    }
    Update-PathFromRegistry
    if (-not (Find-Python)) {
        $installer = Join-Path $env:TEMP "python-$PythonVersion-amd64.exe"
        Invoke-WebRequest "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-amd64.exe" -OutFile $installer -UseBasicParsing -ErrorAction Stop
        Start-Process $installer -Wait -ArgumentList '/quiet', 'InstallAllUsers=0', 'PrependPath=1', 'Include_launcher=1', 'Include_test=0'
        Remove-Item $installer -ErrorAction SilentlyContinue
        Update-PathFromRegistry
    }
}

Write-Host "Filmajánló telepítése" -ForegroundColor Red

# --- 1. Python ---------------------------------------------------------------------------
Write-Step 'Python keresése…'
$Python = Find-Python
if (-not $Python) { Install-Python; $Python = Find-Python }
if (-not $Python) { throw 'Nem sikerült Pythont találni vagy telepíteni. Telepítsd kézzel: https://www.python.org/downloads/ (3.12), majd futtasd újra ezt a parancsot.' }
Write-Ok "Python: $($Python -join ' ')"

# --- 2. Program letöltése --------------------------------------------------------------------
Write-Step "Program letöltése a GitHubról ($Repo)…"
$tmp = Join-Path $env:TEMP ("filmajanlo-" + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $tmp -ErrorAction Stop | Out-Null
$zip = Join-Path $tmp 'app.zip'
Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip -UseBasicParsing -ErrorAction Stop
Expand-Archive $zip -DestinationPath $tmp -Force -ErrorAction Stop
$source = Get-ChildItem $tmp -Directory | Select-Object -First 1
New-Item -ItemType Directory -Path $AppDir -Force -ErrorAction Stop | Out-Null
Copy-Item -Path (Join-Path $source.FullName '*') -Destination $AppDir -Recurse -Force -ErrorAction Stop
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Ok "Helye: $AppDir"

# --- 3. Python-környezet és csomagok ------------------------------------------------------------
$VenvPython = Join-Path $AppDir '.venv\Scripts\python.exe'
if (-not (Test-Path $VenvPython)) {
    Write-Step 'Saját Python-környezet létrehozása…'
    $exe = $Python[0]
    $extra = @()
    if ($Python.Length -gt 1) { $extra = $Python[1..($Python.Length - 1)] }
    & $exe @extra -m venv (Join-Path $AppDir '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'A Python-környezet létrehozása nem sikerült.' }
}
Write-Step 'Csomagok telepítése (első alkalommal 3–6 perc, kb. 700 MB)…'
& $VenvPython -m pip install --upgrade pip --disable-pip-version-check -q 2>&1 | Out-Null
& $VenvPython -m pip install torch --index-url https://download.pytorch.org/whl/cpu --disable-pip-version-check -q
if ($LASTEXITCODE -ne 0) { throw 'A PyTorch telepítése nem sikerült.' }
& $VenvPython -m pip install -r (Join-Path $AppDir 'requirements.txt') --disable-pip-version-check -q
if ($LASTEXITCODE -ne 0) { throw 'A csomagok telepítése nem sikerült.' }
Write-Ok 'Csomagok telepítve.'

Write-Step 'MI-modell letöltése (all-MiniLM-L6-v2, kb. 90 MB)…'
& $VenvPython -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2', device='cpu')" 2>&1 | Out-Null
Write-Ok 'Modell kész.'

$envFile = Join-Path $AppDir '.env'
if (-not (Test-Path $envFile)) { Copy-Item (Join-Path $AppDir '.env.example') $envFile }

# --- 4. Indító és ikonok --------------------------------------------------------------------
Write-Step 'Indító ikon létrehozása…'
$launcher = Join-Path $AppDir 'Filmajanlo.cmd'
@"
@echo off
title Filmajanlo
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1"
echo A Filmajanlo fut. Ezt az ablakot hagyd nyitva; bezarasaval a program leall.
start "" /b powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep -Seconds 6; Start-Process 'http://localhost:8501'"
".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501
"@ | Set-Content -Path $launcher -Encoding ASCII

$shell = New-Object -ComObject WScript.Shell
$targets = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Filmajánló.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'Filmajánló.lnk')
)
foreach ($lnkPath in $targets) {
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = $launcher
    $lnk.WorkingDirectory = $AppDir
    $lnk.IconLocation = "$env:SystemRoot\System32\imageres.dll,18"
    $lnk.Description = 'Filmajánló – személyre szabott filmajánló'
    $lnk.Save()
}
Write-Ok 'Asztali és Start menü ikon: „Filmajánló”.'

Write-Host "`nKész! A program most elindul, és megnyílik a böngészőben (http://localhost:8501)." -ForegroundColor Green
Write-Host 'Később az asztali „Filmajánló” ikonnal indíthatod. Frissítés: futtasd újra ugyanezt a parancsot.'
Start-Process $launcher -WorkingDirectory $AppDir
