param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('CHECK', 'PRINT', 'CONFIRM')]
    [string]$Action,
    [Parameter(Mandatory = $true)]
    [string]$InstallEvidencePath,
    [switch]$PrepareEnvironment,
    [string]$ConfirmLab = '',
    [ValidateSet('', 'OK', 'NO_PAPER', 'WRONG_OUTPUT')]
    [string]$CustomerResult = '',
    [string]$ExePath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot '.venv\Scripts\python.exe'
$requirementsPath = Join-Path $projectRoot 'requirements-inner-lab.txt'
if (-not (Test-Path -LiteralPath $InstallEvidencePath -PathType Leaf)) {
    throw 'InstallEvidencePath must point to the successful v0.1.11 INSTALL JSON that was reviewed.'
}
$InstallEvidencePath = [IO.Path]::GetFullPath($InstallEvidencePath)
if ($Action -eq 'PRINT' -and $ConfirmLab -ne 'PRINT-KV804-TEST-PAGE-LAB') {
    throw 'PRINT requires -ConfirmLab PRINT-KV804-TEST-PAGE-LAB. Have KV804 powered on with paper loaded.'
}
if ($Action -eq 'CONFIRM' -and ($ConfirmLab -ne 'CONFIRM-KV804-PAPER-LAB' -or -not $CustomerResult)) {
    throw 'CONFIRM requires -ConfirmLab CONFIRM-KV804-PAPER-LAB and -CustomerResult OK/NO_PAPER/WRONG_OUTPUT.'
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
    if ($LASTEXITCODE -ne 0) { throw 'Could not install test-print lab dependencies.' }
}
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw 'Run CHECK with -PrepareEnvironment first.'
}
$fileName = switch ($Action) {
    'CHECK' { 'kv804-test-print-check.json' }
    'PRINT' { 'kv804-test-print-result.json' }
    'CONFIRM' { 'kv804-test-print-confirmation.json' }
}
$outputPath = Join-Path $projectRoot "runtime\installer-lab\$fileName"
# Preserve every earlier result if an operator runs a command again.
if (Test-Path -LiteralPath $outputPath) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
    $outputPath = Join-Path $projectRoot "runtime\installer-lab\$stamp-$fileName"
}
Push-Location $projectRoot
try {
    $arguments = @('-m', 'scripts.kv804_test_print_lab', '--action', $Action,
        '--install-evidence', $InstallEvidencePath, '--output', $outputPath)
    if ($ConfirmLab) { $arguments += @('--confirm-lab', $ConfirmLab) }
    if ($CustomerResult) { $arguments += @('--customer-result', $CustomerResult) }
    if ($ExePath) { $arguments += @('--exe-path', $ExePath) }
    & $pythonPath @arguments
    $runnerExit = $LASTEXITCODE
} finally { Pop-Location }
exit $runnerExit
