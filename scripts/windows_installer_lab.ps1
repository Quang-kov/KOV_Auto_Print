[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$InstallerPath,
    [string]$OutputDirectory = ".\runtime\installer-lab",
    [switch]$RunInteractiveInstaller
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$ExpectedSha256 = "7700a317c81d740c1f662fe75044259efb57e5bad120b3e502173e0e0d99e102"
$ExpectedSigner = "CN=KiotViet Technology Corporation"

function Get-OptionalPropertyValue {
    param(
        [Parameter(Mandatory = $true)]
        [object]$InputObject,
        [Parameter(Mandatory = $true)]
        [string]$Name
    )
    $property = $InputObject.PSObject.Properties[$Name]
    if ($null -eq $property) {
        return $null
    }
    return $property.Value
}

function Get-TargetedInstallState {
    $registryPaths = @(
        "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
        "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
    )
    $installed = foreach ($registryPath in $registryPaths) {
        foreach ($entry in @(Get-ItemProperty -Path $registryPath -ErrorAction SilentlyContinue)) {
            $displayName = Get-OptionalPropertyValue -InputObject $entry -Name "DisplayName"
            if ($null -ne $displayName -and [string]$displayName -match "KiotViet.*Hardware|Hardware.*KiotViet") {
                [pscustomobject][ordered]@{
                    DisplayName = [string]$displayName
                    DisplayVersion = Get-OptionalPropertyValue -InputObject $entry -Name "DisplayVersion"
                    Publisher = Get-OptionalPropertyValue -InputObject $entry -Name "Publisher"
                    InstallLocation = Get-OptionalPropertyValue -InputObject $entry -Name "InstallLocation"
                }
            }
        }
    }
    $processNames = Get-Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ProcessName -match "Kiot|Hardware" } |
        Select-Object -ExpandProperty ProcessName -Unique
    [ordered]@{
        installed_entries = @($installed)
        matching_process_names = @($processNames)
    }
}

$resolved = (Resolve-Path -LiteralPath $InstallerPath).Path
$output = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Path $output -Force | Out-Null
$hash = (Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash.ToLowerInvariant()
$signature = Get-AuthenticodeSignature -LiteralPath $resolved
$version = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($resolved)
$os = Get-CimInstance Win32_OperatingSystem

$signer = $null
if ($null -ne $signature.SignerCertificate) {
    $signer = [ordered]@{
        subject = $signature.SignerCertificate.Subject
        issuer = $signature.SignerCertificate.Issuer
        thumbprint = $signature.SignerCertificate.Thumbprint
        not_before_utc = $signature.SignerCertificate.NotBefore.ToUniversalTime().ToString("o")
        not_after_utc = $signature.SignerCertificate.NotAfter.ToUniversalTime().ToString("o")
    }
}
$timestampSigner = $null
if ($null -ne $signature.TimeStamperCertificate) {
    $timestampSigner = [ordered]@{
        subject = $signature.TimeStamperCertificate.Subject
        issuer = $signature.TimeStamperCertificate.Issuer
        thumbprint = $signature.TimeStamperCertificate.Thumbprint
    }
}

$report = [ordered]@{
    collected_at_utc = [DateTime]::UtcNow.ToString("o")
    file_name = [System.IO.Path]::GetFileName($resolved)
    file_size_bytes = (Get-Item -LiteralPath $resolved).Length
    sha256 = $hash
    expected_sha256_match = ($hash -eq $ExpectedSha256)
    authenticode = [ordered]@{
        status = $signature.Status.ToString()
        status_message = $signature.StatusMessage
        expected_signer_match = ($null -ne $signer -and $signer["subject"].Contains($ExpectedSigner))
        signer = $signer
        timestamp_signer = $timestampSigner
    }
    file_version = $version.FileVersion
    product_version = $version.ProductVersion
    product_name = $version.ProductName
    company_name = $version.CompanyName
    windows = [ordered]@{
        caption = $os.Caption
        version = $os.Version
        build_number = $os.BuildNumber
        architecture = $os.OSArchitecture
    }
    before_install = Get-TargetedInstallState
    interactive_install = [ordered]@{ requested = [bool]$RunInteractiveInstaller; launched = $false; exit_code = $null }
}

$reportPath = Join-Path $output "installer-lab-result.json"
$report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $reportPath -Encoding UTF8

if (-not $report["expected_sha256_match"]) {
    throw "SHA-256 does not match the reviewed installer. Nothing was run. Report: $reportPath"
}
if ($signature.Status -ne [System.Management.Automation.SignatureStatus]::Valid -or -not $report["authenticode"]["expected_signer_match"]) {
    throw "Authenticode trust or signer validation failed. Nothing was run. Report: $reportPath"
}

if ($RunInteractiveInstaller) {
    Write-Warning "This will run the reviewed web installer and may install software on this Windows machine. Use a lab machine only."
    $confirmation = Read-Host "Type RUN-KIOTVIET-LAB to continue"
    if ($confirmation -ne "RUN-KIOTVIET-LAB") {
        throw "Interactive installation cancelled."
    }
    $process = Start-Process -FilePath $resolved -PassThru -Wait
    $report["interactive_install"]["launched"] = $true
    $report["interactive_install"]["exit_code"] = $process.ExitCode
    $report["after_install"] = Get-TargetedInstallState
    $report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $reportPath -Encoding UTF8
}

Write-Host "Lab evidence written to: $reportPath"
Write-Host "No UltraViewer credentials or customer data were collected."
