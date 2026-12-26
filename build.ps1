param(
    [ValidateSet("onefile", "onedir", "all")]
    [string]$Mode = "onefile"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$PyInstaller = Join-Path $Root ".venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $PyInstaller)) {
    throw "PyInstaller not found at $PyInstaller. Please set up .venv first."
}

if ($Mode -eq "onefile" -or $Mode -eq "all") {
    Write-Host "=== Building standalone single-file .exe ===" -ForegroundColor Cyan
    & $PyInstaller --noconfirm --clean "build_exe.spec"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $ExePath = Join-Path $Root "dist\影框印记_FrameCraft.exe"
    if (-not (Test-Path $ExePath)) { throw "Expected EXE not produced: $ExePath" }
    $SizeMB = [math]::Round((Get-Item $ExePath).Length / 1MB, 1)
    Write-Host "OK: $ExePath ($SizeMB MB)" -ForegroundColor Green
}

if ($Mode -eq "onedir" -or $Mode -eq "all") {
    Write-Host "=== Building portable green-folder edition ===" -ForegroundColor Cyan
    & $PyInstaller --noconfirm --clean "build_onedir.spec"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $DirPath = Join-Path $Root "dist\影框印记_FrameCraft_绿色版"
    if (-not (Test-Path $DirPath)) { throw "Expected folder not produced: $DirPath" }
    # Provide an external assets/fonts folder hint for drag-in Wang Xizhi TTF
    $ExtFonts = Join-Path $DirPath "assets\fonts"
    New-Item -ItemType Directory -Force -Path $ExtFonts | Out-Null
    Copy-Item (Join-Path $Root "assets\fonts\README.txt") (Join-Path $ExtFonts "README.txt") -Force
    Write-Host "OK: $DirPath" -ForegroundColor Green
}
