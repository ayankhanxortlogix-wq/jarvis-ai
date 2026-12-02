param(
    [switch]$AutoStart
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OneFileExe = Join-Path $ProjectDir "dist\JARVIS.exe"
$OneDirExe = Join-Path $ProjectDir "dist\JARVIS\JARVIS.exe"

$InstallDir = Join-Path $env:LOCALAPPDATA "JARVIS"
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null

if (Test-Path $OneFileExe) {
    Copy-Item -Path $OneFileExe -Destination (Join-Path $InstallDir "JARVIS.exe") -Force
} elseif (Test-Path $OneDirExe) {
    Copy-Item -Path (Join-Path $ProjectDir "dist\JARVIS\*") -Destination $InstallDir -Recurse -Force
} else {
    Write-Error "dist\JARVIS.exe not found. Run .\build_windows.ps1 first."
    exit 1
}

$ExePath = Join-Path $InstallDir "JARVIS.exe"
$IconPath = $ExePath
$WshShell = New-Object -ComObject WScript.Shell

function Set-JarvisShortcut([string]$ShortcutPath) {
    try {
        $sc = $WshShell.CreateShortcut($ShortcutPath)
        $sc.TargetPath = $ExePath
        $sc.WorkingDirectory = $InstallDir
        if (Test-Path $IconPath) {
            $sc.IconLocation = "$IconPath,0"
        }
        $sc.Description = "JARVIS Personal AI Desktop App"
        $sc.Save()
    } catch {
        if (-not (Test-Path $ShortcutPath)) {
            throw
        }
        Write-Warning "Kept existing shortcut at $ShortcutPath (could not overwrite: $($_.Exception.Message))"
    }
}

# Start Menu Shortcut
$StartMenu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\JARVIS.lnk"
Set-JarvisShortcut $StartMenu

# Desktop Shortcut
$Desktop = Join-Path ([Environment]::GetFolderPath("Desktop")) "JARVIS.lnk"
Set-JarvisShortcut $Desktop

if ($AutoStart) {
    Set-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -Name "JARVIS_Assistant" -Value "`"$ExePath`""
    Write-Host "Auto-start with Windows enabled (HKCU Startup)." -ForegroundColor Cyan
}

Write-Host "JARVIS installed to $InstallDir with Desktop & Start Menu shortcuts." -ForegroundColor Green
