$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ProjectDir
$DistDir = Join-Path $ProjectDir "dist\JARVIS"

if (-not (Test-Path (Join-Path $DistDir "JARVIS.exe"))) {
    Write-Error "dist\JARVIS\JARVIS.exe not found. Run .\build_windows.ps1 first."
    exit 1
}

$StagingDir = Join-Path $ProjectDir "build\release_pkg"
if (Test-Path $StagingDir) {
    Remove-Item -Path $StagingDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path (Join-Path $StagingDir "JARVIS") | Out-Null
Copy-Item -Path "$DistDir\*" -Destination (Join-Path $StagingDir "JARVIS") -Recurse -Force

# 1-click portable runner
$RunBat = @"
@echo off
start "" "%~dp0JARVIS\JARVIS.exe"
"@
Set-Content -Path (Join-Path $StagingDir "Run_JARVIS.bat") -Value $RunBat -Encoding ASCII

# 1-click Windows installer (copies to %LOCALAPPDATA%\JARVIS + shortcuts + opens app)
$InstallBat = @"
@echo off
setlocal
set "INSTALL_DIR=%LOCALAPPDATA%\JARVIS"
echo Installing J.A.R.V.I.S. AI Desktop App to "%INSTALL_DIR%"...
if not exist "%INSTALL_DIR%" mkdir "%INSTALL_DIR%"
xcopy "%~dp0JARVIS\*" "%INSTALL_DIR%\" /E /Y /Q >nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $exe='%LOCALAPPDATA%\JARVIS\JARVIS.exe'; $ico='%LOCALAPPDATA%\JARVIS\_internal\frontend\assets\jarvis-icon.ico'; foreach($p in @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'JARVIS.lnk'),(Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\JARVIS.lnk'))){ try{$s=$ws.CreateShortcut($p);$s.TargetPath=$exe;$s.WorkingDirectory='%LOCALAPPDATA%\JARVIS';if(Test-Path $ico){$s.IconLocation=$ico+',0'};$s.Save()}catch{} }"
echo Done! Launching J.A.R.V.I.S...
start "" "%INSTALL_DIR%\JARVIS.exe"
"@
Set-Content -Path (Join-Path $StagingDir "Install_JARVIS.bat") -Value $InstallBat -Encoding ASCII

# Quick start instructions
$ReadmeTxt = @"
J.A.R.V.I.S. — Personal AI Desktop App
Built by Ayan Khan (GoHighLevel Expert & Front-End Developer)

HOW TO USE (NO PYTHON NEEDED):
1. Extract all files from this ZIP folder.
2. Double-click "Install_JARVIS.bat" to install with Desktop & Start Menu shortcuts (or double-click "Run_JARVIS.bat" to run directly).
3. On first launch, enter your Name & Email to activate the app.
4. Unlock with Login ID: Jarvis and default PIN: 0310 (or click Unlock with Windows Hello). You can change your password anytime in Security & Permissions.
"@
Set-Content -Path (Join-Path $StagingDir "README.txt") -Value $ReadmeTxt -Encoding UTF8

$DownloadsDir = Join-Path $RepoRoot "downloads"
New-Item -ItemType Directory -Force -Path $DownloadsDir | Out-Null
$ZipOut = Join-Path $DownloadsDir "JARVIS-Windows.zip"
$DistZipOut = Join-Path $ProjectDir "dist\JARVIS-Windows.zip"

if (Test-Path $ZipOut) { Remove-Item $ZipOut -Force }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::CreateFromDirectory($StagingDir, $ZipOut, [System.IO.Compression.CompressionLevel]::Optimal, $false)
Copy-Item -Path $ZipOut -Destination $DistZipOut -Force

$SizeMB = [math]::Round((Get-Item $ZipOut).Length / 1MB, 2)
Write-Host "Created $ZipOut ($SizeMB MB)" -ForegroundColor Green
