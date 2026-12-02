$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Split-Path -Parent $ProjectDir
$OneFileExe = Join-Path $ProjectDir "dist\JARVIS.exe"
$OneDirExe = Join-Path $ProjectDir "dist\JARVIS\JARVIS.exe"

$StagingDir = Join-Path $ProjectDir "build\release_pkg"
if (Test-Path $StagingDir) {
    Remove-Item -Path $StagingDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path (Join-Path $StagingDir "JARVIS") | Out-Null

if (Test-Path $OneFileExe) {
    Copy-Item -Path $OneFileExe -Destination (Join-Path $StagingDir "JARVIS\JARVIS.exe") -Force
} elseif (Test-Path $OneDirExe) {
    Copy-Item -Path (Join-Path $ProjectDir "dist\JARVIS\*") -Destination (Join-Path $StagingDir "JARVIS") -Recurse -Force
} else {
    Write-Error "dist\JARVIS.exe not found. Run .\build_windows.ps1 first."
    exit 1
}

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
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ws=New-Object -ComObject WScript.Shell; $exe='%LOCALAPPDATA%\JARVIS\JARVIS.exe'; foreach($p in @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'JARVIS.lnk'),(Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\JARVIS.lnk'))){ try{$s=$ws.CreateShortcut($p);$s.TargetPath=$exe;$s.WorkingDirectory='%LOCALAPPDATA%\JARVIS';$s.IconLocation=$exe+',0';$s.Save()}catch{} }"
echo Done! Launching J.A.R.V.I.S...
start "" "%INSTALL_DIR%\JARVIS.exe"
"@
Set-Content -Path (Join-Path $StagingDir "Install_JARVIS.bat") -Value $InstallBat -Encoding ASCII

# Quick start instructions
$ReadmeTxt = @"
J.A.R.V.I.S. — Personal AI Desktop App
Built by Ayan Khan (GoHighLevel Expert & Front-End Developer)

HOW TO USE (NO PYTHON & NO PASSWORD NEEDED FOR CLIENTS):
1. Extract all files from this ZIP folder.
2. Double-click "Install_JARVIS.bat" (or "Run_JARVIS.bat").
3. Enter your Name & Email to activate — no password is required!
4. Ask J.A.R.V.I.S. any question via Voice or Chat (optional OpenAI/Gemini/Groq API Key can be added inside API Key tab if desired).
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
