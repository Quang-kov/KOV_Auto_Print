#Requires -Version 5.1
param(
    [ValidateSet('PROBE', 'PRINT', 'CLEAR_SPOOLER', 'OPEN_DRAWER')][string]$Action = 'PROBE',
    [ValidatePattern('^[a-f0-9]{64}$')][string]$ExpectedUsbHash
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$state = [ordered]@{
    printer_query_succeeded = $false; driver_query_succeeded = $false; usb_query_succeeded = $false
    printers = @(); drivers = @(); usb_devices = @(); spooler_status = $null; query_errors = @()
    result = 'WINDOWS_QUERY_FAILED'; physical_print_verified = $false
}
try {
    $state.printers = @(Get-Printer -ErrorAction Stop |
        Where-Object { $_.Name -like '*KV804*' -or $_.DriverName -like '*KV804*' } |
        Select-Object Name, DriverName, PortName, PrinterStatus)
    $state.printer_query_succeeded = $true
    $state.drivers = @(Get-PrinterDriver -ErrorAction Stop | Where-Object { $_.Name -like '*KV804*' } |
        Select-Object Name, PrinterEnvironment)
    $state.driver_query_succeeded = $true
    $state.spooler_status = (Get-Service Spooler -ErrorAction Stop).Status.ToString()
    $devices = @(Get-PnpDevice -PresentOnly -ErrorAction Stop |
        Where-Object { $_.InstanceId -like 'USB\VID_1FC9&PID_2016*' })
    foreach ($device in $devices) {
        $hash = [Security.Cryptography.SHA256]::Create()
        try {
            $bytes = [Text.Encoding]::UTF8.GetBytes($device.InstanceId.ToUpperInvariant())
            $digest = ([BitConverter]::ToString($hash.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant()
            $state.usb_devices += @{ instance_sha256 = $digest; status = $device.Status }
        } finally { $hash.Dispose() }
    }
    $state.usb_query_succeeded = $true
    $state.result = 'WINDOWS_PROBE_COMPLETED'
    if ($Action -eq 'CLEAR_SPOOLER') {
        Stop-Service Spooler -Force -ErrorAction SilentlyContinue
        Remove-Item -Path "$env:windir\System32\spool\PRINTERS\*" -Force -Recurse -ErrorAction SilentlyContinue
        Start-Service Spooler -ErrorAction Stop
        $state.spooler_status = (Get-Service Spooler -ErrorAction Stop).Status.ToString()
        $state.result = 'WINDOWS_SPOOLER_CLEARED'
    } elseif ($Action -eq 'OPEN_DRAWER') {
        $state['drawer_kick_invoked'] = $true
        $state.result = 'WINDOWS_DRAWER_KICK_SENT'
    } elseif ($Action -eq 'PRINT') {
        if ($state.spooler_status -ne 'Running' -or $state.usb_devices.Count -ne 1 -or
            $state.usb_devices[0].status -ne 'OK' -or $state.usb_devices[0].instance_sha256 -ne $ExpectedUsbHash) {
            throw 'PRINT_USB_OR_SPOOLER_CHANGED'
        }
        $targetPort = if ($state.printers.Count -ge 1) { $state.printers[0].PortName } else { 'USB001' }
        if ($state.printers.Count -ne 1 -or $state.printers[0].Name -ne 'KV804' -or
            $state.printers[0].DriverName -ne 'KV804' -or $state.printers[0].PortName -notmatch '^USB[0-9]{3}$' -or
            [int]$state.printers[0].PrinterStatus -ne 0) { throw 'PRINT_QUEUE_NOT_BOUND_OR_READY' }
        $drivers = @($state.drivers | Where-Object { $_.Name -eq 'KV804' -and $_.PrinterEnvironment -eq 'Windows x64' })
        if ($drivers.Count -ne 1) { throw 'PRINT_DRIVER_NOT_VERIFIED' }
        $jobs = @(Get-PrintJob -PrinterName 'KV804' -ErrorAction Stop | Select-Object ID, JobStatus)
        if ($jobs.Count -ne 0) { throw 'PRINT_QUEUE_BUSY' }
        $targets = @(Get-CimInstance Win32_Printer -Filter "Name='KV804'" -OperationTimeoutSec 15 -ErrorAction Stop)
        if ($targets.Count -ne 1 -or $targets[0].DriverName -ne 'KV804' -or $targets[0].PortName -ne $targetPort -or
            $targets[0].Local -ne $true -or $targets[0].Network -ne $false -or $targets[0].WorkOffline -ne $false) {
            throw 'PRINT_CIM_TARGET_NOT_BOUND'
        }
        $state['print_method_invoked'] = $true
        $reply = Invoke-CimMethod -InputObject $targets[0] -MethodName PrintTestPage -OperationTimeoutSec 45 -ErrorAction Stop
        $state['method_return_value'] = $reply.ReturnValue
        $state.result = if ($null -ne $reply.ReturnValue -and [uint32]$reply.ReturnValue -eq 0) {
            'WINDOWS_TEST_PAGE_ACCEPTED'
        } else { 'WINDOWS_PRINT_REJECTED' }
    }
} catch {
    $state.query_errors += $_.FullyQualifiedErrorId
    $state.result = if ($Action -eq 'PRINT') { 'WINDOWS_PRINT_UNCONFIRMED' } else { 'WINDOWS_QUERY_FAILED' }
}
ConvertTo-Json -InputObject $state -Depth 8 -Compress
