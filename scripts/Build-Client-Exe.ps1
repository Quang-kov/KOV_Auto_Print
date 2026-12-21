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

if ($RunTests) {
    Write-Host 'Chay regression suite truoc khi build...'
    & python.exe -m unittest discover -s tests 2>&1 | Select-Object -Last 3
    if ($LASTEXITCODE -ne 0) { throw 'Regression FAIL - khong build.' }
}

Write-Host 'Kiem tra/cài PyInstaller...'
& python.exe -m pip show pyinstaller *>$null
if ($LASTEXITCODE -ne 0) { & python.exe -m pip install pyinstaller }

Write-Host 'Kiem tra pywin32 (bat buoc cho in/spooler)...'
& python.exe -c "import win32print" *>$null
if ($LASTEXITCODE -ne 0) { & python.exe -m pip install pywin32 }

Write-Host 'Build onefile/noconsole...'
& python.exe -m PyInstaller --noconfirm --clean --onefile --noconsole --name KiotViet_Auto_Print `
    --hidden-import win32print --hidden-import win32api --hidden-import pywintypes `
    --hidden-import pythoncom --hidden-import win32timezone `
    client\kiotviet_auto_print_app.py

if ($LASTEXITCODE -ne 0) { throw 'PyInstaller build that bai.' }
$out = Join-Path $root 'dist\KiotViet_Auto_Print.exe'
if (-not (Test-Path $out)) { throw 'Khong thay exe output.' }

$size = [math]::Round((Get-Item $out).Length / 1MB, 1)
Write-Host ''
Write-Host ("BUILD OK: " + $out + " (" + $size + " MB)") -ForegroundColor Green
Write-Host 'Kiem tra tren may Windows sach (khong co Python) truoc khi phat hanh:'
Write-Host '  1. Mo exe - UI hien, PIN hien thi (offline demo neu chua co backend).'
Write-Host '  2. Nut "Xóa kẹt lệnh in" va "In thử" hoat dong khong loi DLL.'
Write-Host '  3. Neu backend chay: PIN that 6 so do Broker cap, nut Ket noi lai OK.'
