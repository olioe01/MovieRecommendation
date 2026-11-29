# Filmajánló – automatikus frissítés indításkor (Windows).
# Az indító ikon minden indítás előtt lefuttatja. Ha a GitHubon újabb verzió van, letölti és
# telepíti; a beállítások (.env) és az adatok (data\) megmaradnak. Internet nélkül kihagyja.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$Repo = 'olioe01/MovieRecommendation'
$Branch = 'main'
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# Ha a program egy korábbi példánya még fut (pl. nyitva maradt az ablaka), leállítjuk: különben
# foglalt marad a port, és a régi folyamat a frissített fájlokkal hibásan működne.
try {
    $venv = (Join-Path $AppDir '.venv') + '\*'
    Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction Stop |
        Where-Object { $_.ExecutablePath -like $venv } |
        ForEach-Object {
            Write-Host 'Korábban elindított Filmajánló leállítása...'
            & taskkill.exe /PID $_.ProcessId /T /F | Out-Null
        }
} catch { }

function Get-Ver([string]$text) {
    try { return [version](($text -replace '[^0-9.]', '').Trim('.')) } catch { return [version]'0.0' }
}

try {
    $local = Get-Ver (Get-Content (Join-Path $AppDir 'VERSION') -Raw -ErrorAction Stop)
    $remoteText = (Invoke-WebRequest "https://raw.githubusercontent.com/$Repo/$Branch/VERSION" -UseBasicParsing -TimeoutSec 8).Content
    $remote = Get-Ver $remoteText
} catch {
    Write-Host 'Frissítés keresése kihagyva (nincs internet).'
    exit 0
}
if ($remote -le $local) { exit 0 }

Write-Host "Új verzió: $local -> $remote, frissítés..." -ForegroundColor Cyan
$tmp = Join-Path $env:TEMP ('filmajanlo-update-' + [guid]::NewGuid().ToString('N'))
try {
    New-Item -ItemType Directory -Path $tmp -ErrorAction Stop | Out-Null
    $zip = Join-Path $tmp 'app.zip'
    Invoke-WebRequest "https://github.com/$Repo/archive/refs/heads/$Branch.zip" -OutFile $zip -UseBasicParsing -TimeoutSec 120 -ErrorAction Stop
    Expand-Archive $zip -DestinationPath $tmp -Force -ErrorAction Stop
    $source = Get-ChildItem $tmp -Directory | Select-Object -First 1
    $reqFile = Join-Path $AppDir 'requirements.txt'
    $oldReq = if (Test-Path $reqFile) { (Get-FileHash $reqFile).Hash } else { '' }
    Get-ChildItem $source.FullName -Force | Where-Object { $_.Name -notin @('.env', 'data', '.venv') } |
        ForEach-Object { Copy-Item $_.FullName -Destination $AppDir -Recurse -Force -ErrorAction Stop }
    if ((Get-FileHash $reqFile).Hash -ne $oldReq) {
        Write-Host 'Új csomagok telepítése...'
        & (Join-Path $AppDir '.venv\Scripts\python.exe') -m pip install -r $reqFile --disable-pip-version-check -q
    }
    Write-Host "Frissítve: $remote" -ForegroundColor Green
} catch {
    Write-Host "A frissítés nem sikerült ($_), a jelenlegi verzió indul." -ForegroundColor Yellow
} finally {
    Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
exit 0
