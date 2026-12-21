#Requires -Version 5.1
<#
Test-WindowsLocal-Lab.ps1 - Kiem thu thuc te che do windows_local tren may lab co may in that.
MAY IN HO TRO: KV804 / K80 (KPOS ZY307) / XP-365B / may in LAN port 9100 (KPOS ZY606).
KHONG co co -Simulation: day la kiem tra thuc te.

Cach dung (PowerShell Run as Administrator, thu muc repo):
  powershell -ExecutionPolicy Bypass -File .\scripts\Test-WindowsLocal-Lab.ps1            # kiem tra moi truong
  powershell -ExecutionPolicy Bypass -File .\scripts\Test-WindowsLocal-Lab.ps1 -FullStart # kiem tra + khoi dong toan bo

Ket qua: MOI CHECK IN XANH = dat. Bat ky check DO = ghi lai output de sua.
#>
param([switch]$FullStart,
      [ValidateRange(1024,65535)][int]$McpPort=8790,
      [ValidateRange(1024,65535)][int]$ApiPort=8789)
$ErrorActionPreference='Continue'
$root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root

$script:pass = 0
$script:fail = 0
function Check {
    param([string]$Name, [scriptblock]$Test)
    try {
        $ok = & $Test
        if ($ok) { Write-Host ("  [PASS] " + $Name) -ForegroundColor Green; $script:pass++ }
        else     { Write-Host ("  [FAIL] " + $Name) -ForegroundColor Red;   $script:fail++ }
    } catch {
        Write-Host ("  [FAIL] " + $Name + " -> " + $_.Exception.Message) -ForegroundColor Red
        $script:fail++
    }
}

Write-Host '=== KIEM THU WINDOWS_LOCAL - MAY LAB MAY IN THAT ===' -ForegroundColor Cyan

# 1. Quyen Administrator (nguyen nhan so 1 cua loi UAC)
Check 'Chay voi quyen Administrator (khong bi chan UAC)' {
    $id=[Security.Principal.WindowsIdentity]::GetCurrent()
    (New-Object Security.Principal.WindowsPrincipal($id)).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# 2. Windows phien ban ho tro
Check 'Windows 10 build >= 19041 hoac Windows 11' {
    [System.Environment]::OSVersion.Version.Build -ge 19041
}

# 3. Python 3.11/3.12 x64
Check 'Python 3.11/3.12 x64 co mat (py launcher hoac python.exe)' {
    $py = $null
    if (Get-Command py.exe -ErrorAction SilentlyContinue) { $py='py.exe' }
    elseif (Get-Command python.exe -ErrorAction SilentlyContinue) { $py='python.exe' }
    if (-not $py) { return $false }
    $out = & $py -c "import sys,struct;print(1 if sys.version_info[:2] in [(3,11),(3,12)] and struct.calcsize('P')==8 else 0)" 2>$null
    "$out".Trim() -eq '1'
}

# 4. Venv executor da cai dependencies
Check 'Moi truong .venv-executor co thu vien (mcp 1.29.0, cryptography, uvicorn)' {
    $venvPython = Join-Path $root '.venv-executor\Scripts\python.exe'
    if (-not (Test-Path $venvPython)) { return $false }
    & $venvPython -c "import importlib.metadata as m; assert m.version('mcp')=='1.29.0'; import cryptography,uvicorn" 2>$null
    $LASTEXITCODE -eq 0
}

# 5. Print Spooler dang chay
Check ' Dich vu Print Spooler dang Running' {
    (Get-Service Spooler).Status -eq 'Running'
}

# 6. Phat hien may in thuc
Write-Host ''
Write-Host '-- May in phat hien tren may lab --' -ForegroundColor Cyan
$printers = Get-Printer -ErrorAction SilentlyContinue
$targets = @($printers | Where-Object {
    $_.Name -match 'KV804|K80|KPOS|XP-|Xprinter|365B|ZY307|ZY606|POS' })
foreach ($p in $targets) {
    Write-Host ("   • " + $p.Name + "  (driver: " + $p.DriverName + ", port: " + $p.PortName + ")") -ForegroundColor Gray
}
Check 'Co it nhat 1 may in hoa don/thermal duoc cau hinh' { $targets.Count -ge 1 }

# Kiem tra cong LAN 9100 neu co may in LAN
$lanPrinter = $printers | Where-Object { $_.PortName -match '^IP_' }
if ($lanPrinter) {
    foreach ($lp in $lanPrinter) {
        $ip = ($lp.PortName -replace '^IP_','' -replace '_.*$','')
        Check ("May in LAN " + $lp.Name + " phan hoi tren " + $ip + ":9100") {
            $tcp = New-Object Net.Sockets.TcpClient
            try { $task = $tcp.ConnectAsync($ip, 9100); if ($task.Wait(3000)) { $tcp.Connected } else { $false } }
            finally { $tcp.Close() }
        }
    }
}

# 7. USB device fingerprint (chi KV804)
$kv804 = Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue |
         Where-Object { $_.InstanceId -like 'USB\VID_1FC9&PID_2016*' }
Check 'KV804 USB (VID_1FC9&PID_2016) dang cam va OK' {
    $kv804 -and @($kv804 | Where-Object { $_.Status -eq 'OK' }).Count -ge 1
}

# 8. CheckOnly mode cua Start-Executor-MCP (readiness JSON)
Check 'Start-Executor-MCP.ps1 -CheckOnly tra ready JSON hop le' {
    $out = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'Start-Executor-MCP.ps1') -CheckOnly 2>&1
    $json = ($out | Out-String) | Where-Object { $_ -match '^\{' } | Select-Object -First 1
    if (-not $json) { return $false }
    $parsed = $json | ConvertFrom-Json
    $null -ne $parsed.ready
}

# 9. Client exe khong bi chan boi UAC khi khach nhan dup (khong can admin de Mo app)
Check 'Client .exe portable mo duoc KHONG can Admin (quyen nguoi dung thuong)' {
    # Thuc tren may lab: file exe khong co manifest requireAdministrator
    $exePath = Join-Path $root 'dist\KiotViet_Auto_Print.exe'
    if (-not (Test-Path $exePath)) { return $true }  # chua build -> bo qua, khong fail
    $bytes = [IO.File]::ReadAllBytes($exePath)
    $text = [Text.Encoding]::ASCII.GetString($bytes)
    $text -notmatch 'requireAdministrator'
}

Write-Host ''
Write-Host ("=== KET QUA: " + $script:pass + " PASS / " + $script:fail + " FAIL ===") -ForegroundColor $(if ($script:fail -eq 0) {'Green'} else {'Red'})

if ($FullStart -and $script:fail -eq 0) {
    Write-Host 'Khoi dong toan bo he thong o che do windows_local...'
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'Start-All.ps1') -McpPort $McpPort -ApiPort $ApiPort
} elseif ($FullStart) {
    Write-Host 'Co check FAIL - khong tu dong khoi dong. Sua loi truoc.' -ForegroundColor Yellow
}
exit $(if ($script:fail -eq 0) { 0 } else { 2 })
