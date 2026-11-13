param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('INSPECT', 'INSTALL', 'REARM')]
    [string]$Action,
    [switch]$PrepareEnvironment,
    [string]$ConfirmLab = '',
    [string]$ExePath = '',
    [string]$PreviousInstallEvidencePath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$requirementsPath = Join-Path $projectRoot 'requirements-inner-lab.txt'
$inspectionPath = Join-Path $projectRoot 'runtime\installer-lab\kv804-inner-inspection.json'
$outputPath = $inspectionPath

if ($Action -eq 'INSTALL') {
    if ($ConfirmLab -ne 'INSTALL-KV804-INNER-LAB') {
        throw 'INSTALL requires -ConfirmLab INSTALL-KV804-INNER-LAB'
    }
    if (-not (Test-Path -LiteralPath $inspectionPath -PathType Leaf)) {
        throw 'Run INSPECT first. Do not close its installer window before INSTALL.'
    }
    $outputPath = Join-Path $projectRoot 'runtime\installer-lab\kv804-inner-install-result.json'
}
if ($Action -eq 'REARM') {
    if ($ConfirmLab -ne 'REARM-KV804-PREINSTALL-LAB') {
        throw 'REARM requires -ConfirmLab REARM-KV804-PREINSTALL-LAB'
    }
    if (-not $PreviousInstallEvidencePath -or -not (Test-Path -LiteralPath $PreviousInstallEvidencePath -PathType Leaf)) {
        throw 'REARM requires -PreviousInstallEvidencePath pointing to the reviewed v0.1.10 install-result JSON.'
    }
    $PreviousInstallEvidencePath = [IO.Path]::GetFullPath($PreviousInstallEvidencePath)
    $outputPath = Join-Path $projectRoot 'runtime\installer-lab\kv804-inner-rearm-result.json'
}
if (-not (Test-Path -LiteralPath $requirementsPath -PathType Leaf)) {
    throw "Project files missing at $projectRoot"
}
if ($PrepareEnvironment) {
    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        $launcher = Get-Command py -ErrorAction SilentlyContinue
        if ($null -eq $launcher) { throw 'Python launcher missing. Install Python 3.12 x64 first.' }
        & $launcher.Source -3.12 -m venv (Join-Path $projectRoot '.venv')
        if ($LASTEXITCODE -ne 0) { throw 'Could not create Python 3.12 environment.' }
    }
    & $pythonPath -m pip install -r $requirementsPath
    if ($LASTEXITCODE -ne 0) { throw 'Could not install inner-lab dependencies.' }
}
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw 'Run REARM or INSPECT with -PrepareEnvironment first.'
}
Push-Location $projectRoot
try {
    $arguments = @('-m', 'scripts.kv804_inner_driver_lab', '--action', $Action,
        '--inspection', $inspectionPath, '--output', $outputPath)
    if ($ConfirmLab) { $arguments += @('--confirm-lab', $ConfirmLab) }
    if ($ExePath) { $arguments += @('--exe-path', $ExePath) }
    if ($PreviousInstallEvidencePath) { $arguments += @('--previous-install-evidence', $PreviousInstallEvidencePath) }
    & $pythonPath @arguments
    $runnerExit = $LASTEXITCODE
} finally { Pop-Location }
exit $runnerExit
