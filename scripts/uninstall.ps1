# Remove FastFetch from Windows. Run through uninstall.cmd.
#
#   uninstall.cmd           remove the environment, shortcuts and browser registration
#   uninstall.cmd -Purge    also delete settings, download history, logs and saved sign-ins
#   uninstall.cmd -Yes      don't ask for confirmation
# Never touches downloaded files, the project source, Python or FFmpeg.

param([switch]$Purge, [switch]$Yes)

$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
$Venv = Join-Path $Root ".venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"
$Data = Join-Path $env:APPDATA "FastFetch"

function Say($m) { Write-Host "==> $m" -ForegroundColor Cyan }
function Ok($m)  { Write-Host " v  $m" -ForegroundColor Green }

if (-not $Yes) {
    Write-Host "This removes FastFetch's environment (.venv), shortcuts and browser registration."
    if ($Purge) { Write-Host "It also DELETES your settings, download history and logs in: $Data" }
    Write-Host "Downloaded files are kept."
    $r = Read-Host "Continue? [y/N]"
    if ($r -notmatch '^(y|yes)$') { Write-Host "Cancelled."; exit 0 }
}

Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*fastfetch.main*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Say "Removing browser registration"
if (Test-Path $VenvPy) {
    Push-Location $Root
    & $VenvPy -m fastfetch.browser.install_native_host --uninstall | Out-Null
    Pop-Location
}
foreach ($k in @("Google\Chrome", "Microsoft\Edge", "Chromium")) {
    Remove-Item "HKCU:\Software\$k\NativeMessagingHosts\com.fastfetch.native" -ErrorAction SilentlyContinue
}
Ok "Browser registration removed (remove the extension itself from the browser's extensions page)"

Say "Removing shortcuts"
Remove-Item (Join-Path ([Environment]::GetFolderPath("Programs")) "FastFetch.lnk") -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath("Desktop")) "FastFetch.lnk") -ErrorAction SilentlyContinue
Ok "Shortcuts removed"

if ($Purge -and (Test-Path $VenvPy)) {
    Say "Removing saved sign-ins from Windows Credential Manager"
    Push-Location $Root
    & $VenvPy -c "from fastfetch.database.database import Database; from fastfetch.config.settings import app_data_dir; from fastfetch.utils.credentials import CredentialStore; p = app_data_dir() / 'fastfetch.db'; s = CredentialStore(); [s.delete(f'download:{r.id}') for r in (Database(p).list() if p.exists() else [])]" 2>$null
    Pop-Location
}

Say "Removing the Python environment"
Remove-Item -Recurse -Force $Venv, (Join-Path $Root ".install-state"), (Join-Path $Root ".pytest_cache") -ErrorAction SilentlyContinue
Get-ChildItem $Root -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
Ok ".venv removed"

if ($Purge) {
    Remove-Item -Recurse -Force $Data -ErrorAction SilentlyContinue
    Ok "Removed $Data"
} else {
    Write-Host "   Your settings and history were kept in: $Data  (use -Purge to delete them)"
}
Write-Host ""
Ok "FastFetch was uninstalled. Python and FFmpeg were left installed."
Write-Host "   To delete the program completely, also delete this folder: $Root"
