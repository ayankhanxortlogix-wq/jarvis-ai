$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectDir

$PyInstaller = "C:\Users\pc\Downloads\JARVIS\.venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstaller)) {
    $PyInstaller = "pyinstaller"
}

Write-Host "Building tamper-resistant single-file JARVIS executable..." -ForegroundColor Cyan
& $PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "JARVIS" `
    --icon "frontend\assets\jarvis-icon.ico" `
    --add-data "frontend;frontend" `
    --collect-all "webview" `
    --collect-all "pythonnet" `
    --collect-all "clr_loader" `
    --hidden-import "uvicorn.logging" `
    --hidden-import "uvicorn.loops.auto" `
    --hidden-import "uvicorn.protocols.http.auto" `
    --hidden-import "uvicorn.protocols.websockets.auto" `
    --hidden-import "uvicorn.lifespan.on" `
    "jarvis.py"

Write-Host "Build complete! Output executable: $ProjectDir\dist\JARVIS.exe" -ForegroundColor Green
