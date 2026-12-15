@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ROOT=%~dp0"
if not exist "%ROOT%app\desk.py" goto :missing_app

set "MARKER=%ROOT%.qixi-launcher.txt"
set "QIXI_MARKER=%MARKER%"
set "QIXI_PYTHONW="
set "QIXI_MODE="
if exist "%MARKER%" for /f "usebackq delims=" %%A in (`powershell.exe -NoProfile -NonInteractive -Command "Get-Content -LiteralPath $env:QIXI_MARKER -Encoding Unicode -TotalCount 2 -ErrorAction SilentlyContinue"`) do call :store_marker "%%A"
if not defined QIXI_PYTHONW goto :first_run
if not exist "%QIXI_PYTHONW%" goto :first_run
if /i "%QIXI_MODE%"=="runtime-tcl" (
  set "TCL_LIBRARY=%ROOT%runtime\tcl\tcl8.6"
  set "TK_LIBRARY=%ROOT%runtime\tcl\tk8.6"
) else (
  set "TCL_LIBRARY="
  set "TK_LIBRARY="
)
cd /d "%ROOT%app"
start "" "%QIXI_PYTHONW%" -E -B -X utf8 desk.py
exit /b 0

:store_marker
if not defined QIXI_PYTHONW (
  set "QIXI_PYTHONW=%~1"
) else if not defined QIXI_MODE (
  set "QIXI_MODE=%~1"
)
exit /b 0

:first_run
set "FIRST_RUN=%ROOT%tools\first_run.py"
if not exist "%FIRST_RUN%" goto :missing_first_run
cd /d "%ROOT%"
if exist "%ROOT%runtime\python.exe" goto :try_runtime
goto :try_venv

:try_runtime
set "TCL_LIBRARY=%ROOT%runtime\tcl\tcl8.6"
set "TK_LIBRARY=%ROOT%runtime\tcl\tk8.6"
"%ROOT%runtime\python.exe" -E -B -c "import tkinter, venv, ensurepip" >nul 2>nul
if errorlevel 1 goto :try_venv
if exist "%ROOT%runtime\pythonw.exe" (
  start "" "%ROOT%runtime\pythonw.exe" -E -B -X utf8 "%FIRST_RUN%"
  exit /b 0
)
"%ROOT%runtime\python.exe" -E -B -X utf8 "%FIRST_RUN%"
exit /b %errorlevel%

:try_venv
if not exist "%ROOT%.venv\Scripts\python.exe" goto :try_launcher
set "TCL_LIBRARY="
set "TK_LIBRARY="
"%ROOT%.venv\Scripts\python.exe" -E -B -c "import tkinter" >nul 2>nul
if errorlevel 1 goto :try_launcher
if exist "%ROOT%.venv\Scripts\pythonw.exe" (
  start "" "%ROOT%.venv\Scripts\pythonw.exe" -E -B -X utf8 "%FIRST_RUN%"
  exit /b 0
)
"%ROOT%.venv\Scripts\python.exe" -E -B -X utf8 "%FIRST_RUN%"
exit /b %errorlevel%

:try_launcher
set "TCL_LIBRARY="
set "TK_LIBRARY="
py -3.12 -E -B -c "import tkinter" >nul 2>nul
if not errorlevel 1 goto :run_py
python -E -B -c "import sys, tkinter; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)" >nul 2>nul
if not errorlevel 1 goto :run_python
echo CPython 3.12 with Tcl/Tk was not found.
echo Extract the full release package, or install 64-bit CPython 3.12 with Tcl/Tk.
pause
exit /b 1

:run_py
py -3.12 -E -B -X utf8 "%FIRST_RUN%"
exit /b %errorlevel%

:run_python
python -E -B -X utf8 "%FIRST_RUN%"
exit /b %errorlevel%

:missing_app
echo app\desk.py was not found. Extract the whole archive first.
pause
exit /b 1

:missing_first_run
echo tools\first_run.py was not found. Extract the whole archive first.
pause
exit /b 1
