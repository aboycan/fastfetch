# FastFetch installer for Windows 10/11. Run through install.cmd.
#
#   install.cmd                  install everything FastFetch needs and add a Start menu shortcut
#   install.cmd -Dev             also install test/build tools and run the test suite
#   install.cmd -NoFFmpeg        skip FFmpeg
#   install.cmd -ExtensionId <id>  also register the Chrome/Edge extension
#   install.cmd -Yes             don't ask before installing Python/FFmpeg with winget
# Needs an internet connection: it downloads Python packages (about 500 MB, mostly
# the Qt interface library) and, if missing, Python and FFmpeg.
# Works with Windows PowerShell 5.1. Safe to run again.

param([switch]$Dev, [switch]$NoFFmpeg, [switch]$Yes, [string]$ExtensionId = "")

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"

function Say($m)  { Write-Host "==> $m" -ForegroundColor Cyan }
function Ok($m)   { Write-Host " v  $m" -ForegroundColor Green }
function Warn($m) { Write-Host " !  $m" -ForegroundColor Yellow }
function Die($m)  { Write-Host " x  $m" -ForegroundColor Red; exit 1 }
function Confirm($q) {
    if ($Yes) { return $true }
    $r = Read-Host "$q [Y/n]"
    return -not ($r -match '^(n|no)$')
}
function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                [Environment]::GetEnvironmentVariable("Path", "User")
}
function Test-Python($cmd, $argsList) {
    try {
        & $cmd @argsList -c "import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>$null
        return $LASTEXITCODE -eq 0
    } catch { return $false }
}
function Find-Python {
    foreach ($v in @("3.14", "3.13", "3.12")) {
        if ((Get-Command py -ErrorAction SilentlyContinue) -and (Test-Python "py" @("-$v"))) { return @("py", "-$v") }
    }
    $p = Get-Command python -ErrorAction SilentlyContinue
    if ($p -and $p.Source -notlike "*WindowsApps*" -and (Test-Python $p.Source @())) { return @($p.Source) }
    return $null
}

Say "Checking the internet connection (needed during installation)"
try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri "https://pypi.org/simple/pip/" -Method Head -TimeoutSec 15 -UseBasicParsing | Out-Null
    Ok "Connected"
} catch {
    Die "Cannot reach https://pypi.org. An internet connection is required to install FastFetch (it downloads about 500 MB of packages). Check your connection or proxy, then run install.cmd again."
}

# ---------------------------------------------------------------- 1. Python
Say "Checking Python (3.12 or newer)"
$py = Find-Python
if (-not $py) {
    Warn "Python 3.12+ was not found."
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Die "Install Python 3.12+ from https://www.python.org/downloads/ (tick 'Add python.exe to PATH'), then run install.cmd again."
    }
    if (-not (Confirm "Install Python 3.12 with winget?")) { Die "Python is required." }
    winget install --id Python.Python.3.12 -e --scope user --accept-package-agreements --accept-source-agreements
    Refresh-Path
    $py = Find-Python
    if (-not $py) { Die "Python was installed but is not visible yet. Open a new terminal and run install.cmd again." }
}
$pyExe = $py[0]; $pyArgs = @($py | Select-Object -Skip 1)
Ok ("Using " + (& $pyExe @pyArgs --version))

# ---------------------------------------------------------------- 2. environment + packages
Say "Setting up the Python environment in .venv"
if ((Test-Path $VenvPy) -and -not (Test-Python $VenvPy @())) {
    Warn "Existing .venv uses an old Python; recreating it."
    Remove-Item -Recurse -Force $Venv
}
if (-not (Test-Path $VenvPy)) {
    & $pyExe @pyArgs -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Die "Could not create the virtual environment." }
}
$req = if ($Dev) { "requirements-dev.txt" } else { "requirements.txt" }
function Pip-Install {
    # Hide pip's "Cache entry deserialization failed" noise (stale cache from an
    # older pip) and clear that cache once so it stops for good.
    # Continue: in PowerShell 5.1, redirected native stderr would otherwise abort under "Stop".
    $ErrorActionPreference = "Continue"
    $out = & $VenvPy -m pip install --quiet --disable-pip-version-check @args 2>&1
    $code = $LASTEXITCODE
    $out | Where-Object { "$_" -notmatch "Cache entry deserialization failed" } | ForEach-Object { Write-Host $_ }
    if ($out | Where-Object { "$_" -match "Cache entry deserialization failed" }) {
        & $VenvPy -m pip cache purge *> $null
        Ok "Cleared pip's outdated download cache"
    }
    return $code
}
Pip-Install --upgrade pip | Out-Null
if ((Pip-Install --upgrade -r (Join-Path $Root $req)) -ne 0) { Die "Package installation failed (see the messages above)." }
Ok "Python packages installed"

# ---------------------------------------------------------------- 3. FFmpeg
if (-not $NoFFmpeg) {
    Say "Checking FFmpeg (merges video/audio and converts media)"
    if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
        Ok "FFmpeg is installed"
    } elseif ((Get-Command winget -ErrorAction SilentlyContinue) -and (Confirm "Install FFmpeg with winget?")) {
        winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
        Refresh-Path
        if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { Ok "FFmpeg installed" }
        else { Warn "FFmpeg installed; it becomes visible after you sign out and in (or set its path in Settings)." }
    } else {
        Warn "FFmpeg not installed: ordinary downloads work; media merging and conversion won't."
    }
}

# ---------------------------------------------------------------- 4. shortcuts
Say "Creating shortcuts"
$shell = New-Object -ComObject WScript.Shell
$icon = Join-Path $Root "fastfetch\gui\resources\fastfetch.ico"
$targets = @((Join-Path ([Environment]::GetFolderPath("Programs")) "FastFetch.lnk"),
             (Join-Path ([Environment]::GetFolderPath("Desktop")) "FastFetch.lnk"))
foreach ($lnkPath in $targets) {
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = Join-Path $Venv "Scripts\pythonw.exe"   # pythonw: no console window
    $lnk.Arguments = "-m fastfetch.main"
    $lnk.WorkingDirectory = $Root
    $lnk.IconLocation = $icon
    $lnk.Description = "FastFetch - Download Faster. Download Smarter."
    $lnk.Save()
}
Ok "Start menu and desktop shortcuts created"

# ---------------------------------------------------------------- 5. browser (optional)
if ($ExtensionId) {
    Say "Registering the browser extension"
    Push-Location $Root
    & $VenvPy -m fastfetch.browser.install_native_host --install --extension-id $ExtensionId
    Pop-Location
}

# ---------------------------------------------------------------- 6. verify
Say "Checking the installation"
Push-Location $Root
& $VenvPy -m fastfetch.cli diagnostics
if ($Dev) {
    Say "Running the test suite"
    & $VenvPy -m pytest -q
    if ($LASTEXITCODE -ne 0) { Pop-Location; Die "Some tests failed." }
}
Pop-Location

Write-Host ""
Ok "FastFetch is installed."
Write-Host "   Start it with:   fastfetch.cmd   (or the FastFetch shortcut in the Start menu)"
Write-Host "   Remove it with:  uninstall.cmd"
