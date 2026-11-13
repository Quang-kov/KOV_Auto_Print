param([string]$Output = "")

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)

function Read-OptionalProperty($Object, [string]$Name) {
    if ($null -eq $Object) { return $null }
    $property = $Object.PSObject.Properties[$Name]
    if ($null -eq $property) { return $null }
    return $property.Value
}

function Protect-LabText([string]$Text) {
    $value = $Text
    foreach ($entry in @(
        @{ Path = $env:LOCALAPPDATA; Token = '%LOCALAPPDATA%' },
        @{ Path = $env:APPDATA; Token = '%APPDATA%' },
        @{ Path = $env:USERPROFILE; Token = '%USERPROFILE%' }
    )) {
        if ($entry.Path) { $value = $value -replace [regex]::Escape($entry.Path), $entry.Token }
    }
    $value = $value -replace '[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '<redacted-email>'
    $value = $value -replace '(https?://[^\s?]+)\?[^\s]+', '$1?<redacted-query>'
    return $value
}

$report = [ordered]@{
    runner_version = '0.1.11'
    collected_at_utc = [DateTime]::UtcNow.ToString('o')
    mode = 'read_only_kv804_windows_diagnosis'
    install_action_dispatched = $false
    driver_action_dispatched = $false
    print_action_dispatched = $false
    physical_print_verified = $false
    printer_query_succeeded = $false
    driver_query_succeeded = $false
    usb_query_succeeded = $false
    usb_devices = @()
    printers = @()
    drivers = @()
    spooler_status = $null
    app_state = $null
    cached_installers = @()
    relevant_install_log_lines = @()
    query_errors = @()
}

try {
    $report.printers = @(Get-Printer -ErrorAction Stop |
        Where-Object { $_.Name -like '*KV804*' -or $_.DriverName -like '*KV804*' } |
        Select-Object Name, DriverName, PortName, PrinterStatus)
    $report.printer_query_succeeded = $true
} catch { $report.query_errors += @{ query = 'Get-Printer'; error_id = $_.FullyQualifiedErrorId } }

try {
    $report.drivers = @(Get-PrinterDriver -ErrorAction Stop |
        Where-Object { $_.Name -like '*KV804*' } |
        Select-Object Name, Manufacturer, PrinterEnvironment, MajorVersion)
    $report.driver_query_succeeded = $true
} catch { $report.query_errors += @{ query = 'Get-PrinterDriver'; error_id = $_.FullyQualifiedErrorId } }

try { $report.spooler_status = (Get-Service -Name Spooler -ErrorAction Stop).Status.ToString() }
catch { $report.query_errors += @{ query = 'Spooler'; error_id = $_.FullyQualifiedErrorId } }

# Shared VID/PID: confirms a physical USB instance, not the printer model.
# Only the isolated, operator-confirmed KV804 lab is allowed by the inner runner.
try {
    $devices = @(Get-PnpDevice -PresentOnly -ErrorAction Stop |
        Where-Object { $_.InstanceId -like 'USB\VID_1FC9&PID_2016*' })
    foreach ($device in $devices) {
        $hash = [Security.Cryptography.SHA256]::Create()
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($device.InstanceId.ToUpperInvariant())
            $identityHash = ([BitConverter]::ToString($hash.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant()
        } finally { $hash.Dispose() }
        $report.usb_devices += @{ instance_sha256 = $identityHash; status = $device.Status }
    }
    $report.usb_query_succeeded = $true
} catch { $report.query_errors += @{ query = 'Get-PnpDevice'; error_id = $_.FullyQualifiedErrorId } }

$appDataDir = Join-Path $env:APPDATA 'kv-hardware-driver'
$statePath = Join-Path $appDataDir 'driver-state\kv804.json'
if (Test-Path -LiteralPath $statePath -PathType Leaf) {
    try {
        $state = Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json
        $report.app_state = [ordered]@{
            device_id = Read-OptionalProperty $state 'device_id'
            driver_id = Read-OptionalProperty $state 'driver_id'
            installed_version = Read-OptionalProperty $state 'installed_version'
            printer_driver_name = Read-OptionalProperty $state 'printer_driver_name'
            oem_inf_name = Read-OptionalProperty $state 'oem_inf_name'
            installed_at = Read-OptionalProperty $state 'installed_at'
        }
    } catch { $report.query_errors += @{ query = 'app-state'; error_id = $_.FullyQualifiedErrorId } }
}

# The app stores packages as cache/drivers/{driverId}-{version}.{extension}.
$cacheDir = Join-Path $appDataDir 'cache\drivers'
if (Test-Path -LiteralPath $cacheDir -PathType Container) {
    try {
        foreach ($file in @(Get-ChildItem -LiteralPath $cacheDir -File -Filter 'kv804-*' |
            Where-Object { $_.Extension -in @('.exe', '.msi', '.inf', '.kvdrv', '.zip', '.rar') } |
            Select-Object -First 20)) {
            $entry = [ordered]@{
                name = $file.Name
                path = Protect-LabText $file.FullName
                size_bytes = $file.Length
                last_write_utc = $file.LastWriteTimeUtc.ToString('o')
                sha256 = $null
                file_description = $null
                product_name = $null
                product_version = $null
            }
            if ($file.Length -le 536870912) {
                $entry.sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
            }
            if ($file.Extension -eq '.exe') {
                $version = [Diagnostics.FileVersionInfo]::GetVersionInfo($file.FullName)
                $entry.file_description = Protect-LabText $version.FileDescription
                $entry.product_name = Protect-LabText $version.ProductName
                $entry.product_version = $version.ProductVersion
            }
            $report.cached_installers += $entry
        }
    } catch { $report.query_errors += @{ query = 'kv804-cache'; error_id = $_.FullyQualifiedErrorId } }
}

# Keep only installer diagnostics, not the general application/customer log.
$logDir = Join-Path $appDataDir 'logs'
if (Test-Path -LiteralPath $logDir -PathType Container) {
    try {
        $latestLog = Get-ChildItem -LiteralPath $logDir -Filter 'install-*.log' -File |
            Sort-Object LastWriteTimeUtc -Descending | Select-Object -First 1
        if ($null -ne $latestLog) {
            $report.relevant_install_log_lines = @(Get-Content -LiteralPath $latestLog.FullName -Tail 1500 -Encoding UTF8 |
                Where-Object { $_ -match '\[install(?::exe(?::err)?)?\]' } |
                Select-Object -Last 100 |
                ForEach-Object { Protect-LabText $_ })
        }
    } catch { $report.query_errors += @{ query = 'install-log'; error_id = $_.FullyQualifiedErrorId } }
}

if (-not $report.printer_query_succeeded -or -not $report.driver_query_succeeded) {
    $report.result = 'WINDOWS_KV804_STATE_QUERY_FAILED'
} elseif (@($report.drivers).Count -eq 0 -and @($report.printers).Count -eq 0) {
    $report.result = 'WINDOWS_KV804_DRIVER_AND_QUEUE_MISSING'
} elseif (@($report.drivers).Count -eq 0) {
    $report.result = 'WINDOWS_KV804_QUEUE_PRESENT_DRIVER_MISSING'
} elseif (@($report.printers).Count -eq 0) {
    $report.result = 'WINDOWS_KV804_DRIVER_PRESENT_QUEUE_MISSING'
} else {
    $report.result = 'WINDOWS_KV804_DRIVER_AND_QUEUE_PRESENT_UNPRINTED'
}
$json = $report | ConvertTo-Json -Depth 8
if ($Output) {
    $fullOutput = [IO.Path]::GetFullPath($Output)
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($fullOutput)) | Out-Null
    [IO.File]::WriteAllText($fullOutput, $json, [Text.UTF8Encoding]::new($false))
    Write-Output "KV804 Windows diagnosis written: $fullOutput"
    Write-Output "Result: $($report.result)"
} else { Write-Output $json }
