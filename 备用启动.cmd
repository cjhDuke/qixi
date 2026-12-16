@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ROOT=%~dp0"
if not exist "%ROOT%app\desk.py" goto :missing_app

set "QIXI_SELECT_PYTHON=1"
goto :first_run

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
"%ROOT%.venv\Scripts\python.exe" -E -B -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>nul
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
py -3 -E -B -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if not errorlevel 1 goto :run_py
python -E -B -c "import sys, tkinter; sys.exit(sys.version_info < (3,10))" >nul 2>nul
if not errorlevel 1 goto :run_python
echo CPython 3.10+ with Tcl/Tk was not found.
echo Extract the full release package, or install 64-bit CPython 3.12 with Tcl/Tk.
pause
exit /b 1

:run_py
py -3 -E -B -X utf8 "%FIRST_RUN%"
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
