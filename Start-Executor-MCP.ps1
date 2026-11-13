#Requires -Version 5.1
param([switch]$Simulation,[switch]$CheckOnly,[switch]$StartTunnel,
      [string]$InnerDriverExePath,[ValidateRange(1024,65535)][int]$McpPort=8790,
      [ValidateRange(1024,65535)][int]$ApiPort=8789)
$ErrorActionPreference='Stop'
try {
    $root=$PSScriptRoot
    if (-not (Test-Path -LiteralPath (Join-Path $root 'requirements-executor.txt'))) { throw 'Can giai nen toan bo ZIP.' }
    Set-Location -LiteralPath $root
    if (-not $Simulation) {
        $identity=[Security.Principal.WindowsIdentity]::GetCurrent()
        $principal=New-Object Security.Principal.WindowsPrincipal($identity)
        if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
            throw 'Mo PowerShell bang Run as Administrator tren may lab cam KV804.'
        }
    }
    $mode=if ($Simulation) {'simulation'} else {'windows_local'}
    $runtime=Join-Path $env:LOCALAPPDATA ('KiotVietPrinterPoC\mcp-executor-020\'+$mode)
    New-Item -ItemType Directory -Path $runtime -Force | Out-Null
    $userSid=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    & icacls.exe $runtime /inheritance:r /grant:r ('*'+$userSid+':(OI)(CI)F') 'SYSTEM:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Khong dat duoc quyen rieng cho runtime.' }
    $python=Join-Path $root '.venv-executor\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $python)) {
        if (Get-Command py.exe -ErrorAction SilentlyContinue) { & py.exe -3.12 -m venv (Join-Path $root '.venv-executor') }
        elseif (Get-Command python.exe -ErrorAction SilentlyContinue) { & python.exe -m venv (Join-Path $root '.venv-executor') }
        else { throw 'Can Python 3.12 x64.' }
        if ($LASTEXITCODE -ne 0) { throw 'Tao moi truong Python that bai.' }
    }
    & $python -c "import sys,struct; assert sys.version_info[:2] in [(3,11),(3,12)] and struct.calcsize('P')==8"
    if ($LASTEXITCODE -ne 0) { throw 'Can Python 3.12 x64.' }
    & $python -c "import importlib.metadata as m; assert m.version('mcp')=='1.29.0'; import cryptography,uvicorn,pywinauto"
    if ($LASTEXITCODE -ne 0) {
        & $python -m pip install -r (Join-Path $root 'requirements-executor.txt')
        if ($LASTEXITCODE -ne 0) { throw 'Cai dependency that bai.' }
    }
    $argsList=@('-X','utf8','-m','scripts.execution_mcp_lab','--mode',$mode,'--runtime-root',$runtime,
        '--mcp-port',"$McpPort",'--api-port',"$ApiPort")
    if ($InnerDriverExePath) { $argsList+=@('--inner-driver-exe',$InnerDriverExePath) }
    # Prepare private config before copying its MCP token; no job is dispatched.
    $setupArgs=$argsList+@('--setup-only')
    & $python @setupArgs
    if ($LASTEXITCODE -ne 0) { throw 'Runtime/profile hien tai khong khop. Khong xoa config de ep chay; gui ma loi de kiem tra.' }
    if ($CheckOnly) { $argsList+='--check-only'; & $python @argsList; exit $LASTEXITCODE }
    foreach ($p in @($McpPort,$ApiPort)) {
        if (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) {
            throw "Port $p da co chuong trinh. Dong launcher cu hoac chon port khac."
        }
    }
    $config=Get-Content -LiteralPath (Join-Path $runtime 'config.json') -Raw | ConvertFrom-Json
    Set-Clipboard -Value ('Bearer '+$config.mcp_token)
    Write-Host 'Da copy Secret Token MCP vao clipboard. Dan vao ElevenLabs; khong gui vao chat.'
    if ($StartTunnel) {
        $cloud='C:\Cloudflared\cloudflared.exe'
        if (-not (Test-Path -LiteralPath $cloud)) { throw 'Khong tim thay C:\Cloudflared\cloudflared.exe' }
        $tunnelScript=Join-Path $root 'scripts\executor_tunnel.ps1'
        Start-Process powershell.exe -ArgumentList @('-NoProfile','-NoExit','-ExecutionPolicy','Bypass','-File',('"'+$tunnelScript+'"'),'-Port',"$McpPort")
    }
    & $python @argsList
    exit $LASTEXITCODE
} catch { Write-Host ('Executor startup: '+$_.Exception.Message) -ForegroundColor Red;exit 2 }
