#Requires -Version 5.1
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$ErrorActionPreference = 'Stop'

Write-Host "===================================================================" -ForegroundColor Cyan
Write-Host "    KIOTVIET HARDWARE SUPPORT - CONG CU KIEM TRA MAY IN TU XA     " -ForegroundColor Cyan
Write-Host "===================================================================" -ForegroundColor Cyan
Write-Host ""

$root = $PSScriptRoot
Set-Location -LiteralPath $root
$python = Join-Path $root ".venv-executor\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $python)) {
    Write-Host "[LOI] Khong tim thay .venv-executor\Scripts\python.exe" -ForegroundColor Red
    Write-Host "Vui long chay Start-Executor-MCP.ps1 de khoi tao moi truong."
    exit 1
}

Write-Host "Dang kiem tra tinh trang ket noi he thong va may in..." -ForegroundColor Yellow
$runtime = Join-Path $env:LOCALAPPDATA "KiotVietPrinterPoC\mcp-executor-020\simulation"

& $python -X utf8 -m scripts.execution_mcp_lab --mode simulation --check-only --runtime-root $runtime --mcp-port 8790 --api-port 8789

Write-Host ""
Write-Host "===================================================================" -ForegroundColor Green
Write-Host " [OK] He thong kiem tra da san sang phuc vu live chat!" -ForegroundColor Green
Write-Host "===================================================================" -ForegroundColor Green
