[CmdletBinding()]
param([string]$PythonExe)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$runtime = Join-Path $root '.runtime'
$statePath = Join-Path $runtime 'processes.json'
if (-not $PythonExe) { $PythonExe = Join-Path $root '.venv\Scripts\python.exe' }
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw 'Install the backend Python environment first; see README.md or pass -PythonExe.' }
$PythonExe = (Resolve-Path -LiteralPath $PythonExe).ProviderPath
$node = (Get-Command node.exe -CommandType Application | Select-Object -First 1).Source
$vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
if (-not (Test-Path -LiteralPath $vite -PathType Leaf)) { throw 'Vite not found. Run npm.cmd ci in frontend first.' }

$null = New-Item -ItemType Directory -Force -Path $runtime
$lock = [IO.File]::Open((Join-Path $runtime 'lifecycle.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
$tracked = @()
$ownsState = $false

function Save-Process($proc, [string]$role, [string]$marker) {
    if (-not $proc -or -not $proc.CreationDate -or -not $proc.ExecutablePath -or -not $proc.CommandLine -or
        $proc.CommandLine.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -lt 0) {
        throw "Cannot verify the $role process. See .runtime logs."
    }
    $script:tracked += [ordered]@{
        role = $role; pid = [int]$proc.ProcessId; created = $proc.CreationDate.ToUniversalTime().Ticks
        executable = $proc.ExecutablePath; command = $proc.CommandLine
    }
    $tmp = "$statePath.tmp"
    [IO.File]::WriteAllText($tmp, (ConvertTo-Json -InputObject @($tracked)), [Text.UTF8Encoding]::new($false))
    if ([IO.File]::Exists($statePath)) {
        Move-Item -LiteralPath $tmp -Destination $statePath -Force
    } else {
        [IO.File]::Move($tmp, $statePath)
    }
}

function Launch([string]$role, [string]$exe, [string[]]$arguments, [string]$directory) {
    $options = @{
        FilePath = $exe; ArgumentList = $arguments; WorkingDirectory = $directory; WindowStyle = 'Hidden'; PassThru = $true
        RedirectStandardOutput = (Join-Path $runtime "$role.stdout.log")
        RedirectStandardError = (Join-Path $runtime "$role.stderr.log")
    }
    $child = Start-Process @options
    Save-Process (Get-CimInstance Win32_Process -Filter "ProcessId = $($child.Id)") $role $directory
}

function Wait-LocalService([string]$role, [int]$port, [string]$url, [string]$marker) {
    $parent = @($tracked | Where-Object { $_.role -eq $role })[0]
    for ($attempt = 0; $attempt -lt 60; $attempt++) {
        $live = Get-CimInstance Win32_Process -Filter "ProcessId = $($parent.pid)"
        if (-not $live -or $live.CreationDate.ToUniversalTime().Ticks -ne $parent.created) {
            throw "$role exited during startup. See .runtime logs."
        }
        foreach ($socket in @(Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $port -State Listen -ErrorAction SilentlyContinue)) {
            if ($socket.OwningProcess -ne $parent.pid) {
                # Windows venv python.exe can launch the process owning the socket.
                $child = Get-CimInstance Win32_Process -Filter "ProcessId = $($socket.OwningProcess)"
                if ($role -ne 'backend' -or -not $child -or $child.ParentProcessId -ne $parent.pid -or
                    $child.CreationDate.ToUniversalTime().Ticks -lt $parent.created -or -not $child.CommandLine -or
                    $child.CommandLine.IndexOf($marker, [StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
                if (-not ($tracked | Where-Object { $_.pid -eq $child.ProcessId })) { Save-Process $child $role $marker }
            }
            try {
                if ((Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 2).StatusCode -eq 200) { return }
            } catch {
                # Listening may precede app startup.
            }
        }
        Start-Sleep -Milliseconds 500
    }
    throw "$role did not become ready at $url. See .runtime logs."
}

try {
    if (Test-Path -LiteralPath $statePath) { throw 'A previous Trace Viewer process record exists. Run stop.ps1 first.' }
    foreach ($port in @(4318, 5173)) {
        if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
            throw "Port $port is already in use; no process was stopped."
        }
    }
    $ownsState = $true
    Launch 'backend' $PythonExe @('-m', 'uvicorn', '--app-dir', ('"{0}"' -f $backend), 'app.main:app', '--host', '127.0.0.1', '--port', '4318', '--no-proxy-headers', '--no-access-log') $backend
    Wait-LocalService 'backend' 4318 'http://127.0.0.1:4318/health' $backend
    Launch 'frontend' $node @(('"{0}"' -f $vite), '--host', '127.0.0.1', '--port', '5173', '--strictPort') $frontend
    Wait-LocalService 'frontend' 5173 'http://127.0.0.1:5173/traces' $frontend
    Write-Host 'Trace Viewer: http://127.0.0.1:5173/traces'
} catch {
    $failure = $_
    $lock.Dispose()
    if ($ownsState -and (Test-Path -LiteralPath $statePath)) {
        try { & (Join-Path $root 'stop.ps1') } catch { Write-Warning "Cleanup incomplete: $_" }
    }
    throw $failure
} finally {
    $lock.Dispose()
}
