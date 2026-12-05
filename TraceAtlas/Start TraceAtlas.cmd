@echo off
setlocal
chcp 65001 >nul 2>&1
pushd "%~dp0collector" || exit /b 1

set "PY_CMD="
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY_CMD=python"
if not defined PY_CMD (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
  if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
  echo [TraceAtlas] Python 3.10+ was not found on PATH.
  echo Please install Python 3.10+ from https://www.python.org/downloads/ and re-run.
  goto failed
)

if not exist ".venv\Scripts\python.exe" (
  echo [TraceAtlas] Creating local Python virtual environment...
  %PY_CMD% -m venv .venv
  if errorlevel 1 goto failed
)

".venv\Scripts\python.exe" -c "import pytest, coverage" >nul 2>&1
if errorlevel 1 (
  echo [TraceAtlas] Installing optional pytest + coverage into .venv...
  ".venv\Scripts\python.exe" -m pip install "pytest>=7,<10" "coverage>=7,<8"
  if errorlevel 1 (
    echo [TraceAtlas] Warning: Could not install pytest/coverage ^(offline or pip restricted^).
    echo [TraceAtlas] Continuing startup using Python standard library...
  )
)

".venv\Scripts\python.exe" -c "import sys; from pathlib import Path; sys.path.insert(0, '.'); from traceatlas.ui_server import WorkspaceHub; WorkspaceHub._ensure_venv_pytest_plugin(Path(sys.prefix))" >nul 2>&1
%PY_CMD% -c "import sys; from pathlib import Path; sys.path.insert(0, '.'); from traceatlas.ui_server import WorkspaceHub; WorkspaceHub._ensure_venv_pytest_plugin(Path(sys.prefix))" >nul 2>&1

set "TA_ARGS=%*"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "try { " ^
  "$port = 8765; if ($env:TA_ARGS -match '--port(?:=|\s+)(\d+)') { $port = [int]$Matches[1] }; " ^
  "$listen = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique); " ^
  "$targets = @(Get-CimInstance Win32_Process -Filter \"Name LIKE 'python%%'\" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match 'traceatlas\s+ui' -and (($listen -contains $_.ProcessId) -or ($port -eq 8765 -and ($_.CommandLine -notmatch '--port' -or $_.CommandLine -match '--port(?:=|\s+)8765\b')) -or ($_.CommandLine -match ('--port(?:=|\s+)' + $port + '\b'))) }); " ^
  "foreach ($p in $targets) { Write-Host ('[TraceAtlas] Stopping previous server (PID ' + $p.ProcessId + ', port ' + $port + ')...'); Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; " ^
  "if ($targets.Count -gt 0) { for ($i = 0; $i -lt 15; $i++) { if (-not (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)) { break }; Start-Sleep -Milliseconds 150 } } " ^
  "} catch {}"

".venv\Scripts\python.exe" -m traceatlas ui --frontend .. --open %*
if errorlevel 1 goto failed
popd
exit /b 0

:failed
echo [TraceAtlas] Startup failed. Check that Python 3.10+ is installed and that the port is available.
pause
popd
exit /b 1
