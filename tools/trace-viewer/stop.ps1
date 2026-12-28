[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$runtime = Join-Path $PSScriptRoot '.runtime'
$statePath = Join-Path $runtime 'processes.json'
if (-not (Test-Path -LiteralPath $runtime -PathType Container)) {
    Write-Host 'No Trace Viewer processes recorded.'
    return
}
# Do not unlink the file after releasing the shared start/stop lock.
$lock = [IO.File]::Open((Join-Path $runtime 'lifecycle.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
try {
    if (-not (Test-Path -LiteralPath $statePath -PathType Leaf)) {
        Write-Host 'No Trace Viewer processes recorded.'
        return
    }
    $records = @(Get-Content -LiteralPath $statePath -Raw -Encoding UTF8 | ConvertFrom-Json)
    [array]::Reverse($records)
    foreach ($record in $records) {
        $processId = [int]$record.pid
        if ($processId -le 0 -or $record.role -notin @('backend','frontend')) { continue }
        $live = Get-CimInstance Win32_Process -Filter "ProcessId = $processId"
        if (-not $live) { continue }
        $marker = Join-Path $PSScriptRoot $record.role
        if (-not $live.CreationDate -or -not $live.CommandLine -or
            $live.CreationDate.ToUniversalTime().Ticks -ne [long]$record.created -or
            $live.ExecutablePath -ine $record.executable -or $live.CommandLine -cne $record.command -or
            $live.CommandLine.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
            Write-Warning "Process $processId is not the recorded Trace Viewer process; left untouched."
            continue
        }
        $process = Get-Process -Id $processId -ErrorAction SilentlyContinue
        if (-not $process) { continue }
        try {
            # Acquire the process handle; check again before terminating it.
            $null = $process.Handle
            $startedAt = $process.StartTime.ToUniversalTime().Ticks
        } catch {
            if (-not (Get-Process -Id $processId -ErrorAction SilentlyContinue)) { continue }
            throw
        }
        if ([Math]::Abs($startedAt - [long]$record.created) -ge 10) {
            Write-Warning "Process $processId changed identity; left untouched."
            continue
        }
        if (-not $process.HasExited) {
            $process.Kill()
            if (-not $process.WaitForExit(4000)) { throw "Trace Viewer process $processId has not stopped." }
        }
    }
    Remove-Item -LiteralPath $statePath
    Write-Host 'Trace Viewer stopped. Trace data and logs were retained.'
} finally {
    $lock.Dispose()
}
