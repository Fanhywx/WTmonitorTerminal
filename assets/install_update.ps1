$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath([Environment]::CurrentDirectory)
$work = [IO.Path]::GetFullPath($env:WT_UPDATE_WORK)
if ([IO.Path]::GetDirectoryName($work) -ne $root -or
    [IO.Path]::GetFileName($work) -notmatch '^\.wt-update-[a-z0-9_]+$' -or
    ([IO.File]::GetAttributes($work) -band [IO.FileAttributes]::ReparsePoint)) {
    exit 1
}
$exeName = 'WTMonitorTerminal.exe'
$exePath = Join-Path $root $exeName
$stage = Join-Path $work 'stage'
$backup = Join-Path $work 'previous'
$units = @($exeName, '_internal', 'licenses', ([string][char]0x4F7F + [char]0x7528 + [char]0x8BF4 + [char]0x660E + '.txt'))
$status = Join-Path $root '.wt-update-error.txt'
$moved = @()
$installed = @()
$lock = $null
$parentClosed = $false
$child = $null
$finish = $false
$phase = 'lock'
$targetVersion = 'unknown'
$childExit = $null

function Write-InstallDiagnostic([string]$code, $problem = $null) {
    $temporary = $null
    try {
        $directory = Join-Path $root '.wt-diagnostics'
        $null = [IO.Directory]::CreateDirectory($directory)
        $target = Join-Path $directory 'update-install.json'
        $temporary = Join-Path $directory ('update-install-' + [Guid]::NewGuid().ToString('N') + '.tmp')
        $event = @{ code = $code; phase = $phase; version = $targetVersion
                    time_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture) }
        if ($null -ne $childExit) { $event.exit_code = $childExit }
        for ($failure = $problem; $failure; $failure = $failure.InnerException) {
            if ($failure -is [ComponentModel.Win32Exception]) {
                $event.winerror = $failure.NativeErrorCode
                break
            }
        }
        [IO.File]::WriteAllText($temporary, ($event | ConvertTo-Json -Compress))
        if ([IO.File]::Exists($target)) { [IO.File]::Replace($temporary, $target, ($temporary + '.previous')) }
        else { [IO.File]::Move($temporary, $target) }
    } catch {
        # Diagnostics must never block installation or recovery.
    } finally {
        if ($temporary) {
            try { [IO.File]::Delete($temporary) } catch {}
            try { [IO.File]::Delete($temporary + '.previous') } catch {}
        }
    }
}

function Move-Unit([string]$source, [string]$target) {
    for ($attempt = 0; $attempt -lt 10; $attempt++) {
        try {
            if ([IO.Directory]::Exists($source)) { [IO.Directory]::Move($source, $target) }
            else { [IO.File]::Move($source, $target) }
            return
        } catch [IO.IOException] {
            if ($attempt -eq 9) { throw }
            Start-Sleep -Milliseconds 200
        }
    }
}

function Start-Terminal([string]$ready = '') {
    $start = New-Object Diagnostics.ProcessStartInfo
    $start.FileName = $exePath
    $start.WorkingDirectory = $root
    $start.UseShellExecute = $false
    $start.EnvironmentVariables.Remove('WT_UPDATE_WORK')
    $start.EnvironmentVariables.Remove('WT_UPDATE_PARENT')
    $start.EnvironmentVariables.Remove('WT_UPDATE_READY')
    if ($ready) { $start.EnvironmentVariables['WT_UPDATE_READY'] = $ready }
    return [Diagnostics.Process]::Start($start)
}

try {
    $lock = [IO.File]::Open((Join-Path $root '.wt-update.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    $phase = 'parent'
    try {
        $versionPath = Join-Path $stage '_internal/update-version.txt'
        $version = [IO.File]::ReadAllText($versionPath).Trim()
        if ($version -cmatch '^v[0-9]{1,5}(\.[0-9]{1,5}){2}$') { $targetVersion = $version }
    } catch {}
    $parent = [Diagnostics.Process]::GetProcessById([int]$env:WT_UPDATE_PARENT)
    $null = $parent.Handle
    if ([IO.File]::Exists($status)) { [IO.File]::Delete($status) }
    [IO.File]::WriteAllText((Join-Path $work 'accepted'), '')
    if (!$parent.WaitForExit(45000)) { throw 'The previous instance did not close.' }
    $parentClosed = $true

    foreach ($process in [Diagnostics.Process]::GetProcessesByName('WTMonitorTerminal')) {
        try { $runningPath = $process.MainModule.FileName } catch { continue }
        if ($runningPath -eq $exePath) {
            $parentClosed = $false  # Keep the other instance; do not start one more.
            throw 'Another instance from this folder is running.'
        }
    }
    foreach ($unit in $units) {
        $item = Join-Path $root $unit
        if ((Test-Path -LiteralPath $item) -and
            ([IO.File]::GetAttributes($item) -band [IO.FileAttributes]::ReparsePoint)) {
            throw 'A program path is a reparse point.'
        }
    }

    $phase = 'backup'
    $null = [IO.Directory]::CreateDirectory($backup)
    foreach ($unit in $units) {
        $old = Join-Path $root $unit
        if (Test-Path -LiteralPath $old) {
            Move-Unit $old (Join-Path $backup $unit)
            $moved += $unit
        }
    }
    # Keep the entry point absent until the rest of the new program is in place.
    $phase = 'replace'
    foreach ($unit in @($units[1], $units[2], $units[3], $units[0])) {
        Move-Unit (Join-Path $stage $unit) (Join-Path $root $unit)
        $installed += $unit
    }
    $ready = Join-Path $work 'ready'
    $phase = 'launch'
    $child = Start-Terminal $ready
    $phase = 'ready'
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    while (![IO.File]::Exists($ready)) {
        if ($child.WaitForExit(150)) {
            $childExit = $child.ExitCode
            throw 'The new version exited before opening its window.'
        }
        if ([DateTime]::UtcNow -gt $deadline) { throw 'The new version did not finish starting.' }
    }
    Write-InstallDiagnostic 'UPDATE_INSTALL_OK'
    $finish = $true
} catch {
    $failure = $_.Exception
    $problem = $failure.Message
    if ($lock) {
        $revert = $moved.Count -gt 0 -or $installed.Count -gt 0
        try {
            if ($child -and !$child.HasExited) {
                $child.Kill()
                if (!$child.WaitForExit(5000)) { throw 'The new process could not be stopped.' }
            }
            for ($i = $installed.Count - 1; $i -ge 0; $i--) {
                $unit = $installed[$i]
                Move-Unit (Join-Path $root $unit) (Join-Path $stage $unit)
            }
            for ($i = $moved.Count - 1; $i -ge 0; $i--) {
                $unit = $moved[$i]
                Move-Unit (Join-Path $backup $unit) (Join-Path $root $unit)
            }
        } catch {
            Write-InstallDiagnostic 'UPDATE_ROLLBACK_FAILED' $failure
            [IO.File]::WriteAllText($status, "$problem`r`nRecovery: $backup`r`n$($_.Exception.Message)")
            exit 1
        }
        try { [IO.File]::WriteAllText($status, $problem) } catch {}
        if ($revert) { Write-InstallDiagnostic 'UPDATE_ROLLBACK_OK' $failure }
        else { Write-InstallDiagnostic 'UPDATE_INSTALL_FAILED' $failure }
        if ($parentClosed) {
            try {
                $null = Start-Terminal
                $finish = $true
            } catch {
                Write-InstallDiagnostic 'UPDATE_ROLLBACK_RESTART_FAILED' $_.Exception
                [IO.File]::AppendAllText($status, "`r`n$($_.Exception.Message)")
            }
        }
    }
    exit 1
} finally {
    if ($lock) { $lock.Dispose() }
    if ($finish) {
        try { [IO.Directory]::Delete($work, $true) } catch {}
    }
}
