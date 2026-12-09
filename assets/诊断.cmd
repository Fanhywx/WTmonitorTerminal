@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "WT_DIAG_SELF=%~f0"
set "WT_DIAG_MODE=%~1"
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -Command "$parts=[IO.File]::ReadAllText($env:WT_DIAG_SELF,[Text.Encoding]::UTF8) -split '(?m)^:WT_DIAG_BODY\r?$',2; if($parts.Count -ne 2){exit 3}; & ([scriptblock]::Create($parts[1]))"
set "WT_DIAG_STATUS=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %WT_DIAG_STATUS%
:WT_DIAG_BODY
$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetDirectoryName($env:WT_DIAG_SELF)
if ([IO.Path]::GetFileName($root) -ieq '_internal') { $root = [IO.Path]::GetDirectoryName($root) }
$exe = Join-Path $root 'WTMonitorTerminal.exe'
$mode = $env:WT_DIAG_MODE
if (!$mode) {
    $answer = Read-Host '按回车只检查文件，或输入 Y 启动终端一次并记录退出代码'
    $mode = if ($answer -ieq 'Y') { '--launch' } else { '--scan' }
}
if ($mode -notin @('--scan', '--launch')) {
    Write-Host '参数可选 --scan 或 --launch。'
    exit 3
}

$lines = [Collections.Generic.List[string]]::new()
$lines.Add('WTMonitorTerminal diagnostics')
$lines.Add('time_utc=' + [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture))
$lines.Add('windows=' + [Environment]::OSVersion.Version.ToString())
$lines.Add('windows_x64=' + [Environment]::Is64BitOperatingSystem)
$version = 'unknown'
try {
    $candidate = [Diagnostics.FileVersionInfo]::GetVersionInfo($exe).ProductVersion
    if ($candidate -cmatch '^[0-9]{1,5}(\.[0-9]{1,5}){2,3}$') { $version = 'v' + $candidate }
} catch {}
$lines.Add('version=' + $version)
$light = [IO.File]::Exists((Join-Path $root 'light-update.json'))
$lines.Add('light_update_manifest=' + $light)
if ($light) {
    $lines.Add('LIGHT_UPDATE_REQUIRES_INSTALLED_BASE')
    try {
        $file = [IO.FileInfo]::new((Join-Path $root 'light-update.json'))
        if ($file.Length -le 1048576) {
            $manifest = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json
            if ($manifest.format -eq 1 -and $manifest.reuse -is [PSCustomObject]) {
                $lines.Add('light_reused_files=' + @($manifest.reuse.PSObject.Properties).Count)
            }
        }
    } catch {}
}

$lines.Add('[runtime]')
$checks = [ordered]@{
    'WTMonitorTerminal.exe' = [IO.File]::Exists($exe)
    '_internal' = [IO.Directory]::Exists((Join-Path $root '_internal'))
    '_internal/base_library.zip' = [IO.File]::Exists((Join-Path $root '_internal/base_library.zip'))
    '_internal/python runtime' = $false
    '_internal/VCRUNTIME140.dll' = [IO.File]::Exists((Join-Path $root '_internal/VCRUNTIME140.dll'))
    '_internal/PySide6/Qt6Core.dll' = [IO.File]::Exists((Join-Path $root '_internal/PySide6/Qt6Core.dll'))
    '_internal/PySide6/Qt6Gui.dll' = [IO.File]::Exists((Join-Path $root '_internal/PySide6/Qt6Gui.dll'))
    '_internal/PySide6/Qt6Widgets.dll' = [IO.File]::Exists((Join-Path $root '_internal/PySide6/Qt6Widgets.dll'))
    '_internal/PySide6/plugins/platforms/qwindows.dll' = [IO.File]::Exists((Join-Path $root '_internal/PySide6/plugins/platforms/qwindows.dll'))
}
if ($checks['_internal']) {
    try {
        foreach ($path in [IO.Directory]::EnumerateFiles((Join-Path $root '_internal'), 'python*.dll')) {
            if ([IO.Path]::GetFileName($path) -cmatch '^python[0-9]{2,4}\.dll$') { $checks['_internal/python runtime'] = $true }
        }
    } catch {}
}
$exitCode = 0
foreach ($name in $checks.Keys) {
    if ($checks[$name]) { $lines.Add("$name=ok") }
    else { $lines.Add("$name=missing-or-inaccessible"); $exitCode = 2 }
}
if ($exitCode -eq 2) { $lines.Add('RUNTIME_FILES_INCOMPLETE') }

function Get-HeatmapStatus([string]$path) {
    if (![IO.File]::Exists($path)) { return 'HEATMAP_PACK_MISSING_OR_INACCESSIBLE' }
    $zip = $null
    $sha = $null
    try {
        $zip = [IO.Compression.ZipFile]::OpenRead($path)
        $entry = $zip.GetEntry('manifest.json')
        if (!$entry -or $entry.Length -gt 1048576) { throw 'manifest' }
        $reader = [IO.StreamReader]::new($entry.Open())
        try { $manifest = $reader.ReadToEnd() | ConvertFrom-Json }
        finally { $reader.Dispose() }
        if ($manifest.schema_version -ne 1 -or $manifest.images -isnot [PSCustomObject]) { throw 'manifest' }
        $images = @($manifest.images.PSObject.Properties)
        if ($images.Count -gt 2048) { throw 'manifest' }
        $sha = [Security.Cryptography.SHA256]::Create()
        foreach ($image in $images) {
            $file = 'images/' + $image.Name + '.webp'
            $meta = $image.Value
            if ($image.Name -cnotmatch '^avg_[a-z0-9_]+$' -or $meta.file -cne $file -or
                $meta.sha256 -cnotmatch '^[0-9a-f]{64}$') { throw 'manifest entry' }
            $entry = $zip.GetEntry($file)
            if (!$entry -or $entry.Length -ne $meta.bytes -or $entry.Length -le 0 -or $entry.Length -gt 12582912) {
                throw 'image entry'
            }
            $stream = $entry.Open()
            try { $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
            finally { $stream.Dispose() }
            if ($digest -cne $meta.sha256) { throw 'image checksum' }
        }
        return 'HEATMAP_PACK_OK images=' + $images.Count
    } catch { return 'HEATMAP_PACK_UNREADABLE' }
    finally {
        if ($sha) { $sha.Dispose() }
        if ($zip) { $zip.Dispose() }
    }
}

$lines.Add('[heatmap files]')
try {
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    foreach ($relative in @('data/heatmaps.zip', '_internal/heatmaps/heatmaps.zip')) {
        $lines.Add($relative + '=' + (Get-HeatmapStatus (Join-Path $root $relative)))
    }
} catch { $lines.Add('HEATMAP_ZIP_CHECK_UNAVAILABLE') }

$lines.Add('[launch]')
if ($mode -eq '--scan') { $lines.Add('LAUNCH_SKIPPED') }
elseif ($light) { $lines.Add('LAUNCH_SKIPPED_LIGHT_PACKAGE') }
elseif (!$checks['WTMonitorTerminal.exe']) { $lines.Add('LAUNCH_EXE_MISSING') }
else {
    $process = $null
    try {
        $start = [Diagnostics.ProcessStartInfo]::new($exe)
        $start.WorkingDirectory = $root
        $start.UseShellExecute = $false
        $process = [Diagnostics.Process]::Start($start)
        if ($process.WaitForExit(15000)) {
            $code = $process.ExitCode
            $hex = [uint32]([int64]$code -band 0xFFFFFFFFL)
            $lines.Add(('LAUNCH_EXIT exit_code={0} exit_hex=0x{1:X8}' -f $code, $hex))
            if ($code -ne 0) { $exitCode = 4 }
        } else { $lines.Add('LAUNCH_RUNNING_AFTER_15S') }
    } catch {
        $exitCode = 4
        $detail = 'LAUNCH_FAILED'
        for ($problem = $_.Exception; $problem; $problem = $problem.InnerException) {
            if ($problem -is [ComponentModel.Win32Exception]) {
                $detail += ' winerror=' + $problem.NativeErrorCode
                break
            }
        }
        $lines.Add($detail)
    } finally { if ($process) { $process.Dispose() } }
}

$codes = [ordered]@{
    'startup' = 'START_(IMPORTS|CONFIG|QT|RESOURCES|WINDOW|READY|FAILED|EXIT_NONZERO)'
    'startup-failure' = 'START_(FAILED|EXIT_NONZERO)'
    'heatmap' = 'HEATMAP_(READY|NO_MAP|PACK_MISSING|PACK_UNREADABLE|IMAGE_READ_FAILED)'
    'update-prepare' = 'UPDATE_(PREPARING|PREPARED|PREPARE_FAILED|CANCELLED)'
    'update-fallback' = 'UPDATE_LIGHT_(DOWNLOAD|REBUILD)_FAILED'
    'update-helper' = 'UPDATE_HELPER_(START_FAILED|NO_RESPONSE)'
    'update-install' = 'UPDATE_(INSTALL_OK|NEW_VERSION_READY|INSTALL_FAILED|ROLLBACK_OK|ROLLBACK_FAILED|ROLLBACK_RESTART_FAILED)'
}
$fields = [ordered]@{
    'phase' = 'imports|config|qt|resources|window|event-loop|preflight|workspace|light-download|light-rebuild|full-download|full-extract|finalize|lock|parent|backup|replace|launch|ready|helper'
    'source' = 'none|custom|bundled'
    'reason' = 'custom-pack-unreadable|custom-image-unreadable|os-error|invalid-package|update-error|other-error|local-file-missing|local-file-invalid|local-file-size|local-file-checksum'
    'mode' = 'light|full'
    'version' = 'v[0-9]{1,5}(\.[0-9]{1,5}){2}|source|unknown'
    'time_utc' = '[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z'
}
foreach ($topic in $codes.Keys) {
    $detail = 'no-record'
    try {
        $file = [IO.FileInfo]::new((Join-Path $root ('.wt-diagnostics/' + $topic + '.json')))
        if ($file.Exists -and $file.Length -le 4096) {
            $event = [IO.File]::ReadAllText($file.FullName) | ConvertFrom-Json
            if ($event.code -is [string] -and $event.code -cmatch ('^(' + $codes[$topic] + ')\z')) {
                $detail = 'code=' + $event.code
                foreach ($field in $fields.Keys) {
                    $value = $event.$field
                    if ($value -is [string] -and $value -cmatch ('^(' + $fields[$field] + ')\z')) {
                        $detail += " $field=$value"
                    }
                }
                foreach ($field in @('errno', 'winerror', 'exit_code')) {
                    $value = $event.$field
                    if (($value -is [int] -or $value -is [long]) -and $value -ge -2147483648L -and $value -le 4294967295L) {
                        $detail += " $field=$value"
                        if ($field -eq 'exit_code') { $detail += (' exit_hex=0x{0:X8}' -f [uint32]([int64]$value -band 0xFFFFFFFFL)) }
                    }
                }
            }
        }
    } catch {}
    $lines.Add("[$topic] $detail")
}
if ([IO.File]::Exists((Join-Path $root '.wt-update-error.txt')) -or
    [IO.File]::Exists((Join-Path $root '.wt-update-error.previous.txt'))) {
    $lines.Add('previous_update_error_available=true')
}

$report = [IO.Path]::Combine([IO.Path]::GetTempPath(), ('WTMonitorTerminal-diagnostic-' + [Guid]::NewGuid().ToString('N') + '.txt'))
try { [IO.File]::WriteAllLines($report, $lines, [Text.UTF8Encoding]::new($true)) }
catch { Write-Host '无法保存诊断报告。'; exit 3 }
Write-Host "诊断报告已保存：$report"
exit $exitCode
