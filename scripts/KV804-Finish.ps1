#Requires -Version 5.1
param(
    [string]$OutputDirectory = 'C:\KiotVietPrinterPoC\kiotviet-printer-poc-v0.1.12\runtime\installer-lab'
)

# Local KV804 lab: finish the already verified installation via Windows itself.
# No Python, installer window, external JSON/profile or package setup is required.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$expectedUsbHash = 'efdf343e4825c562adaaf477cc4bf5fd6b0b00234bac236278605612989a33c2'
$approvedReportHash = '82d0b4efcc8cde47d273fa2095fbfe996873dea34f31622818c0b4f585ec811f'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$outputFile = Join-Path $OutputDirectory ("kv804-finish-$stamp-" + [Guid]::NewGuid().ToString('N').Substring(0, 8) + '.json')
$report = [ordered]@{
    runner_version = '0.1.13.1'
    mode = 'local_windows_kv804_usb_finish'
    collected_at_utc = [DateTime]::UtcNow.ToString('o')
    result = 'KV804_FINISH_BLOCKED'
    installation_status = 'NOT_CHECKED'
    driver_verified = $false
    queue_verified = $false
    print_click_planned = $false
    print_click_returned = $false
    print_action_dispatched = $false
    physical_print_verified = $false
    actions = @()
}
$journal = $null
$journalPath = $null
$guardPath = $null
$guardStream = $null
$ownGuard = $false
$exitCode = 3

function Assert-KV([bool]$Condition, [string]$Reason) {
    if (-not $Condition) { throw $Reason }
}

function Write-JsonAtomic([string]$Path, [object]$Data) {
    $directory = Split-Path -Parent $Path
    [IO.Directory]::CreateDirectory($directory) | Out-Null
    $temp = Join-Path $directory ([IO.Path]::GetFileName($Path) + '.' + [Guid]::NewGuid().ToString('N') + '.tmp')
    $stream = $null
    try {
        $bytes = [Text.UTF8Encoding]::new($false).GetBytes((ConvertTo-Json -InputObject $Data -Depth 12) + [Environment]::NewLine)
        $stream = [IO.File]::Open($temp, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
        $stream.Dispose()
        $stream = $null
        if ([IO.File]::Exists($Path)) {
            # Windows PowerShell coerces $null string arguments to an empty path.
            # Supply a real sibling backup path; preserve the previous checkpoint.
            $backup = Join-Path $directory ([IO.Path]::GetFileName($Path) + '.' + [Guid]::NewGuid().ToString('N') + '.bak')
            [IO.File]::Replace($temp, $Path, $backup)
        }
        else { [IO.File]::Move($temp, $Path) }
    } finally {
        if ($null -ne $stream) { $stream.Dispose() }
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
    }
}

function Update-Journal([string]$Stage) {
    $script:journal['stage'] = $Stage
    $script:journal['updated_at_utc'] = [DateTime]::UtcNow.ToString('o')
    Write-JsonAtomic $script:journalPath $script:journal
}

function Read-VerifiedPrinter {
    $spooler = Get-Service -Name Spooler -ErrorAction Stop
    Assert-KV ($spooler.Status.ToString() -eq 'Running') 'SPOOLER_NOT_RUNNING'
    $queues = @(Get-Printer -ErrorAction Stop | Where-Object { $_.Name -like '*KV804*' -or $_.DriverName -like '*KV804*' })
    Assert-KV ($queues.Count -eq 1) 'KV804_QUEUE_MISSING_OR_AMBIGUOUS'
    $queue = $queues[0]
    Assert-KV ($queue.Name -eq 'KV804' -and $queue.DriverName -eq 'KV804' -and $queue.PortName -eq 'USB001') 'KV804_QUEUE_BINDING_CHANGED'
    $drivers = @(Get-PrinterDriver -Name 'KV804' -ErrorAction Stop | Where-Object { $_.Name -eq 'KV804' -and $_.PrinterEnvironment -eq 'Windows x64' })
    Assert-KV ($drivers.Count -eq 1) 'KV804_X64_DRIVER_NOT_VERIFIED'
    $script:report['driver_verified'] = $true
    $script:report['queue_verified'] = $true
    $script:report['installation_status'] = 'DRIVER_AND_QUEUE_VERIFIED'

    $devices = @(Get-PnpDevice -PresentOnly -ErrorAction Stop | Where-Object { $_.InstanceId -like 'USB\VID_1FC9&PID_2016*' })
    Assert-KV ($devices.Count -eq 1 -and $devices[0].Status -eq 'OK') 'KV804_USB_MISSING_OR_AMBIGUOUS'
    $hasher = [Security.Cryptography.SHA256]::Create()
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($devices[0].InstanceId.ToUpperInvariant())
        $usbHash = ([BitConverter]::ToString($hasher.ComputeHash($bytes))).Replace('-', '').ToLowerInvariant()
    } finally { $hasher.Dispose() }
    Assert-KV ($usbHash -eq $script:expectedUsbHash) 'REVIEWED_KV804_USB_INSTANCE_CHANGED'

    $targets = @(Get-CimInstance -Namespace root/cimv2 -ClassName Win32_Printer -Filter "Name='KV804'" -OperationTimeoutSec 20 -ErrorAction Stop)
    Assert-KV ($targets.Count -eq 1) 'WINDOWS_PRINT_TARGET_MISSING_OR_AMBIGUOUS'
    $target = $targets[0]
    Assert-KV ($target.Name -eq $queue.Name -and $target.DriverName -eq $queue.DriverName -and $target.PortName -eq $queue.PortName) 'WINDOWS_PRINT_TARGET_BINDING_CHANGED'
    Assert-KV ($target.Local -eq $true -and $target.Network -eq $false) 'WINDOWS_PRINT_TARGET_NOT_LOCAL'
    return [pscustomobject]@{
        queue = [ordered]@{ Name = 'KV804'; DriverName = 'KV804'; PortName = 'USB001'; PrinterStatus = [int]$queue.PrinterStatus }
        usb_devices = @([ordered]@{ instance_sha256 = $usbHash; status = 'OK' })
        spooler_status = 'Running'
        work_offline = $target.WorkOffline
        cim_target = $target
    }
}

function Read-JobMetadata {
    # Only the reviewed queue; do not collect customer document names or user names.
    return @(Get-PrintJob -PrinterName 'KV804' -ErrorAction Stop | Select-Object ID, JobStatus, Size, TotalPages, PagesPrinted)
}

function Assert-JournalBinding([hashtable]$Record) {
    Assert-KV ($Record['approved_install_report_canonical_sha256'] -eq $script:approvedReportHash) 'PRINT_JOURNAL_REPORT_BINDING_CHANGED'
    $queue = $Record['queue']
    Assert-KV ($null -ne $queue) 'PRINT_JOURNAL_QUEUE_MISSING'
    Assert-KV ($queue.Name -eq 'KV804' -and $queue.DriverName -eq 'KV804' -and $queue.PortName -eq 'USB001') 'PRINT_JOURNAL_QUEUE_CHANGED'
    $devices = @($Record['usb_devices'])
    Assert-KV ($devices.Count -eq 1 -and $devices[0].instance_sha256 -eq $script:expectedUsbHash -and $devices[0].status -eq 'OK') 'PRINT_JOURNAL_USB_CHANGED'
}

try {
    Assert-KV ($env:OS -eq 'Windows_NT') 'WINDOWS_REQUIRED'
    Write-Host 'KV804 Finish v0.1.13.1'
    Assert-KV (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) 'LOCALAPPDATA_MISSING'
    $journalDirectory = Join-Path $env:LOCALAPPDATA 'KiotVietPrinterPoC\lab-attempts'
    [IO.Directory]::CreateDirectory($journalDirectory) | Out-Null
    $journalPath = Join-Path $journalDirectory 'kv804-inner-test-print.json'
    # Reuse the old CONFIRM lock and print claim, across both Python and PowerShell runners.
    $guardPath = [IO.Path]::ChangeExtension($journalPath, '.confirm.lock')
    try { $guardStream = [IO.File]::Open($guardPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None) }
    catch { throw 'ANOTHER_FINISH_OR_CONFIRMATION_IS_ACTIVE_OR_REQUIRES_REVIEW' }
    $ownGuard = $true
    $before = Read-VerifiedPrinter
    $report['windows_before'] = [ordered]@{ queue = $before.queue; usb_devices = $before.usb_devices; spooler_status = $before.spooler_status }
    Write-Host 'Driver KV804 x64 va may in KV804 / USB001 da duoc Windows xac nhan.'

    $shouldDispatch = $false
    if ([IO.File]::Exists($journalPath)) {
        $stored = Get-Content -LiteralPath $journalPath -Raw -Encoding UTF8 | ConvertFrom-Json
        $journal = @{}
        foreach ($property in $stored.PSObject.Properties) { $journal[$property.Name] = $property.Value }
        Assert-JournalBinding $journal
        if ($journal['stage'] -eq 'CUSTOMER_CONFIRMED' -and $journal['physical_print_verified'] -eq $true) {
            $report['result'] = 'KV804_INSTALL_AND_PRINT_DONE'
            $report['physical_print_verified'] = $true
            $report['confirmation_source'] = 'previous_operator_recorded_customer_response'
            $report['print_request_reused'] = $true
        } elseif ($journal['stage'] -eq 'CLAIMED_BEFORE_PRINT' -and
                  $journal['dispatch_method'] -eq 'Win32_Printer.PrintTestPage' -and
                  $journal['print_click_planned'] -is [bool] -and $journal['print_click_planned'] -eq $false -and
                  $journal['print_click_returned'] -is [bool] -and $journal['print_click_returned'] -eq $false -and
                  $journal['physical_print_verified'] -is [bool] -and $journal['physical_print_verified'] -eq $false -and
                  -not $journal.ContainsKey('method_return_value') -and
                  (-not $journal.ContainsKey('print_action_dispatched') -or
                   ($journal['print_action_dispatched'] -is [bool] -and $journal['print_action_dispatched'] -eq $false))) {
            # v0.1.13 failed saving PLANNED before the one method call. Resume only
            # this verified no-dispatch checkpoint, never an uncertain/planned print.
            $journal['pre_dispatch_checkpoint_resumed'] = $true
            $report['pre_dispatch_checkpoint_resumed'] = $true
            $shouldDispatch = $true
        } else {
            Assert-KV ($journal['stage'] -eq 'AWAITING_CUSTOMER_CONFIRMATION' -and $journal['print_click_planned'] -eq $true -and $journal['print_click_returned'] -eq $true) 'PREVIOUS_PRINT_ATTEMPT_REVIEW_REQUIRED_NO_RETRY'
            $report['print_request_reused'] = $true
            Write-Host 'Da co lan gui in truoc. Chi ghi nhan ket qua, khong gui in them.'
        }
    } else {
        Assert-KV ($before.queue.PrinterStatus -eq 0 -and $before.work_offline -eq $false) 'KV804_QUEUE_NOT_READY'
        $jobs = @(Read-JobMetadata)
        $report['jobs_before'] = $jobs
        Assert-KV ($jobs.Count -eq 0) 'KV804_QUEUE_HAS_PENDING_JOBS'
        $journal = @{
            created_at_utc = [DateTime]::UtcNow.ToString('o')
            stage = 'CLAIMED_BEFORE_PRINT'
            approved_install_report_canonical_sha256 = $approvedReportHash
            queue = $before.queue
            usb_devices = $before.usb_devices
            # Historical identity links back to the reviewed install; it is never used as a live print target.
            identity = [ordered]@{ pid = 5708; creation_filetime = 134357490485912757; window_handle = 1377662; exe_sha256 = '738e4cd0d030b0e1b75c36738d94aa4f8d0ee0ee440626656ab92f1888ac1b08' }
            dispatch_method = 'Win32_Printer.PrintTestPage'
            print_click_planned = $false
            print_click_returned = $false
            physical_print_verified = $false
        }
        $claim = $null
try {
            $claim = [IO.File]::Open($journalPath, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            $bytes = [Text.UTF8Encoding]::new($false).GetBytes((ConvertTo-Json -InputObject $journal -Depth 12))
            $claim.Write($bytes, 0, $bytes.Length)
            $claim.Flush($true)
        } catch { throw 'PRINT_CLAIM_EXISTS_OR_COULD_NOT_BE_SAVED_NO_RETRY' }
        finally { if ($null -ne $claim) { $claim.Dispose() } }
        $shouldDispatch = $true
    }

    if ($shouldDispatch) {
        # Fresh binding and empty-queue checks after the persistent claim, before dispatch.
        $fresh = Read-VerifiedPrinter
        Assert-KV ($fresh.queue.PrinterStatus -eq 0 -and $fresh.work_offline -eq $false) 'KV804_QUEUE_NOT_READY'
        Assert-KV (@(Read-JobMetadata).Count -eq 0) 'KV804_QUEUE_HAS_PENDING_JOBS'
        $journal['print_click_planned'] = $true
        Update-Journal 'PRINT_REQUEST_PLANNED'
        $report['print_click_planned'] = $true
        $report['print_action_dispatched'] = $null
        $report['dispatch_outcome'] = 'UNKNOWN'
        # One local Windows test-page request; no installer, generic dialog or fallback target.
        $reply = Invoke-CimMethod -InputObject $fresh.cim_target -MethodName PrintTestPage -OperationTimeoutSec 45 -ErrorAction Stop
        $report['method_return_value'] = $reply.ReturnValue
        $report['print_click_returned'] = $true
        $journal['method_return_value'] = $reply.ReturnValue
        $journal['print_click_returned'] = $true
        Assert-KV ($null -ne $reply.ReturnValue -and [uint32]$reply.ReturnValue -eq 0) ("WINDOWS_PRINT_TEST_PAGE_FAILED_CODE_" + $reply.ReturnValue)
        $journal['print_action_dispatched'] = $true
        Update-Journal 'AWAITING_CUSTOMER_CONFIRMATION'
        $report['print_action_dispatched'] = $true
        $report['dispatch_outcome'] = 'WINDOWS_PRINT_METHOD_RETURNED_SUCCESS'
        $report['actions'] += 'windows_print_test_page'
        Write-Host 'Windows da nhan yeu cau in thu. Cho giay ra va xem ket qua.'
        Start-Sleep -Seconds 2
        try { $report['jobs_after'] = @(Read-JobMetadata) }
        catch { $report['job_query_after_error_id'] = $_.FullyQualifiedErrorId }
    }

    if ($report['result'] -ne 'KV804_INSTALL_AND_PRINT_DONE') {
        $report['result'] = 'TEST_PAGE_REQUEST_SENT_AWAITING_CUSTOMER_CONFIRMATION'
        # This is a result question, not another authorization or another command.
        $answer = (Read-Host 'Giay ra dung may, dung noi dung/kho? Y=Co, N=Khong ra giay, S=In sai, Enter=Chua ro').Trim().ToUpperInvariant()
        if ($answer -eq 'Y') {
            $journal['customer_result'] = 'OK'
            $journal['physical_print_verified'] = $true
            $journal['confirmation_source'] = 'operator_recorded_customer_response'
            $journal['confirmed_at_utc'] = [DateTime]::UtcNow.ToString('o')
            Update-Journal 'CUSTOMER_CONFIRMED'
            $report['result'] = 'KV804_INSTALL_AND_PRINT_DONE'
            $report['physical_print_verified'] = $true
            $report['confirmation_source'] = 'operator_recorded_customer_response'
        } elseif ($answer -eq 'N' -or $answer -eq 'S') {
            $journal['customer_result'] = if ($answer -eq 'N') { 'NO_PAPER' } else { 'WRONG_OUTPUT' }
            $journal['physical_print_verified'] = $false
            $journal['confirmation_source'] = 'operator_recorded_customer_response'
            $journal['confirmed_at_utc'] = [DateTime]::UtcNow.ToString('o')
            Update-Journal 'CUSTOMER_REPORTED_PRINT_FAILURE'
            $report['customer_result'] = $journal['customer_result']
            $report['result'] = 'PRINT_FAILED_NEEDS_HUMAN'
        }
    }
    $exitCode = if ($report['result'] -eq 'PRINT_FAILED_NEEDS_HUMAN') { 4 } else { 0 }
} catch {
    $report['result'] = 'KV804_FINISH_BLOCKED'
    if ($report.Contains('method_return_value') -and $report['method_return_value'] -eq 0 -and $report['print_click_returned']) {
        $report['result'] = 'PRINT_REQUEST_SENT_REVIEW_REQUIRED'
    }
    $report['reason'] = $_.Exception.Message
    $report['error_id'] = $_.FullyQualifiedErrorId
    if ($report['print_click_planned']) {
        # A timeout can occur after printing started. Never clear the claim or resend.
        try { Update-Journal 'PRINT_REVIEW_REQUIRED_NO_RETRY' }
        catch { $report['journal_update_error_id'] = $_.FullyQualifiedErrorId }
    }
} finally {
    if ($null -ne $guardStream) { $guardStream.Dispose() }
    if ($ownGuard -and [IO.File]::Exists($guardPath)) { [IO.File]::Delete($guardPath) }
    try {
        Write-JsonAtomic $outputFile $report
        Write-Host ('Evidence: ' + $outputFile)
    } catch { Write-Host ('Could not save evidence: ' + $_.FullyQualifiedErrorId) }
    Write-Host ('Result: ' + $report['result'])
    if ($report.Contains('reason')) { Write-Host ('Reason: ' + $report['reason']) }
}
exit $exitCode
