#Requires -Version 5.1
<#
Build-Client-Exe.ps1 - Dong goi KiotViet_Auto_Print.exe v1.1.0 bang PyInstaller.
Chay tren may Windows (khong can Admin):
  powershell -ExecutionPolicy Bypass -File .\scripts\Build-Client-Exe.ps1
Ket qua: dist\KiotViet_Auto_Print.exe (--onefile --noconsole)
#>
param([switch]$RunTests)
$ErrorActionPreference='Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root

$venvPython = Join-Path $root '.venv-executor\Scripts\python.exe'
$python = if (Test-Path -LiteralPath $venvPython) { $venvPython } else { 'python.exe' }
Write-Host ("Using Python: " + $python)

if ($RunTests) {
    Write-Host 'Chay regression suite truoc khi build...'
    & $python -X utf8 -m unittest discover -s tests -q
    if ($LASTEXITCODE -ne 0) { throw 'Regression FAIL - khong build.' }
}

Write-Host 'Kiem tra/cai PyInstaller...'
$ErrorActionPreference = 'Continue'
& $python -m pip show pyinstaller 2>&1 | Out-Null
$hasPyInstaller = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if (-not $hasPyInstaller) {
    $ErrorActionPreference = 'Continue'
    & $python -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { throw 'Cai PyInstaller that bai.' }
    $ErrorActionPreference = 'Stop'
}

Write-Host 'Kiem tra pywin32 (bat buoc cho in/spooler)...'
$ErrorActionPreference = 'Continue'
& $python -c "import win32print" 2>&1 | Out-Null
$hasPyWin32 = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = 'Stop'
if (-not $hasPyWin32) {
    $ErrorActionPreference = 'Continue'
    & $python -m pip install pywin32
    if ($LASTEXITCODE -ne 0) { throw 'Cai pywin32 that bai.' }
    $ErrorActionPreference = 'Stop'
}

Write-Host 'Build onefile/noconsole (nem kem driver KV804 vao exe)...'
$ErrorActionPreference = 'Continue'
$driverDir = Join-Path $root 'assets\kv804-driver'
if (-not (Test-Path (Join-Path $driverDir 'POS Printer Driver V8.204.exe'))) {
    throw 'Thieu assets\kv804-driver\POS Printer Driver V8.204.exe - khong the build v2.0.0.'
}
$addData = @(
    "--add-data=$(Join-Path $driverDir 'POS Printer Driver V8.204.exe');kv804-driver",
    "--add-data=$(Join-Path $driverDir 'Windows x64');kv804-driver\Windows x64",
    "--add-data=$(Join-Path $driverDir 'Windows NT x86');kv804-driver\Windows NT x86"
)
& $python -m PyInstaller --noconfirm --clean --onefile --noconsole --name KiotViet_Auto_Print `
    @addData `
    --hidden-import win32print --hidden-import win32api --hidden-import pywintypes `
    --hidden-import pythoncom --hidden-import win32timezone `
    client\kiotviet_auto_print_app.py
$buildExit = $LASTEXITCODE
$ErrorActionPreference = 'Stop'
if ($buildExit -ne 0) { throw 'PyInstaller build that bai.' }
$out = Join-Path $root 'dist\KiotViet_Auto_Print.exe'
if (-not (Test-Path $out)) { throw 'Khong thay exe output.' }

$size = [math]::Round((Get-Item $out).Length / 1MB, 1)
# Sidecar URL (ghi đè URL mặc định khi deploy; khách không cần gõ gì)
$sidecar = Join-Path $root 'dist\backend_url.txt'
if (-not (Test-Path $sidecar)) { Set-Content -LiteralPath $sidecar -Value '' -Encoding UTF8 }
Write-Host ''
Write-Host ("BUILD OK: " + $out + " (" + $size + " MB, da kem driver KV804)") -ForegroundColor Green
Write-Host '  - driver KV804 nam trong exe (kv804-driver\...); thi co cai that khi khach chua co driver.'
Write-Host 'Kiem tra tren may Windows sach (khong co Python) truoc khi phat hanh:'
Write-Host '  1. Mo exe - UI hien, PIN hien thi (offline demo neu chua co backend).'
Write-Host '  2. Nut "Xóa kẹt lệnh in" va "In thử" hoat dong khong loi DLL.'
Write-Host '  3. Neu backend chay: PIN that 6 so do Broker cap, nut Ket noi lai OK.'
