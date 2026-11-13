param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("SCAN", "INSTALL", "CALIBRATE", "DIAGNOSE")]
    [string]$Action,

    [string]$ConfirmLab = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$pythonPath = Join-Path $projectRoot ".venv\Scripts\python.exe"
$requirementsPath = Join-Path $projectRoot "requirements-windows.txt"
$scanEvidencePath = Join-Path $projectRoot "runtime\installer-lab\kv804-usb-scan-result.json"
$installEvidencePath = Join-Path $projectRoot "runtime\installer-lab\kv804-driver-install-result.json"
$calibrationEvidencePath = Join-Path $projectRoot "runtime\installer-lab\kv804-driver-wizard-calibration.json"
$diagnosisEvidencePath = Join-Path $projectRoot "runtime\installer-lab\kv804-windows-diagnosis.json"

# Read-only diagnosis works without Python, dependencies, CDP or an app restart.
if ($Action -eq "DIAGNOSE") {
    & (Join-Path $PSScriptRoot "collect_kv804_windows_state.ps1") -Output $diagnosisEvidencePath
    return
}

if (-not (Test-Path -LiteralPath $requirementsPath -PathType Leaf)) {
    throw "Sai thư mục dự án: không tìm thấy requirements-windows.txt tại $projectRoot"
}
if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
    throw "Chưa có .venv. Tại thư mục $projectRoot, chạy: py -3.12 -m venv .venv"
}

Push-Location $projectRoot
try {
    if ($Action -eq "SCAN") {
        & $pythonPath -m scripts.scan_kv804_usb_lab `
            --endpoint "http://127.0.0.1:9222/json/list" `
            --title "Hardware Manager" `
            --device-type "RECEIPT" `
            --expected-model "KV804" `
            --expected-connection "USB" `
            --confirm-lab "SCAN-KV804-USB-LAB" `
            --output $scanEvidencePath
    }
    elseif ($Action -eq "INSTALL") {
        if ($ConfirmLab -ne "INSTALL-KV804-DRIVER-LAB") {
            throw "Từ chối cài: -ConfirmLab phải bằng INSTALL-KV804-DRIVER-LAB"
        }
        if (-not (Test-Path -LiteralPath $scanEvidencePath -PathType Leaf)) {
            throw "Chưa có scan evidence. Chạy -Action SCAN trước."
        }
        & $pythonPath -m scripts.install_kv804_driver_lab `
            --endpoint "http://127.0.0.1:9222/json/list" `
            --title "Hardware Manager" `
            --device-type "RECEIPT" `
            --expected-model "KV804" `
            --expected-connection "USB" `
            --expected-driver "kv804-8.205 v8.205" `
            --scan-evidence $scanEvidencePath `
            --confirm-lab $ConfirmLab `
            --output $installEvidencePath
    }
    else {
        if ($ConfirmLab -ne "CALIBRATE-KV804-DRIVER-WIZARD-LAB") {
            throw "Từ chối calibration: -ConfirmLab phải bằng CALIBRATE-KV804-DRIVER-WIZARD-LAB"
        }
        if (-not (Test-Path -LiteralPath $scanEvidencePath -PathType Leaf)) {
            throw "Chưa có scan evidence. Chạy -Action SCAN trước."
        }
        & $pythonPath -m scripts.calibrate_kv804_driver_wizard_lab `
            --endpoint "http://127.0.0.1:9222/json/list" `
            --title "Hardware Manager" `
            --device-type "RECEIPT" `
            --expected-model "KV804" `
            --expected-connection "USB" `
            --expected-driver "kv804-8.205 v8.205" `
            --scan-evidence $scanEvidencePath `
            --confirm-lab $ConfirmLab `
            --output $calibrationEvidencePath
    }

    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}
finally {
    Pop-Location
}
