@echo off
setlocal
cd /d "%~dp0app"
set "ROOT=%~dp0"
if exist "%ROOT%runtime\pythonw.exe" if exist "%ROOT%runtime\Lib\site-packages\torch\__init__.py" if exist "%ROOT%runtime\Lib\site-packages\numpy\__init__.py" (
    set "TCL_LIBRARY=%ROOT%runtime\tcl\tcl8.6"
    set "TK_LIBRARY=%ROOT%runtime\tcl\tk8.6"
    start "" "%ROOT%runtime\pythonw.exe" -B -X utf8 desk.py
    exit /b 0
)
if exist "%ROOT%.venv\Scripts\pythonw.exe" if exist "%ROOT%.venv\Lib\site-packages\torch\__init__.py" if exist "%ROOT%.venv\Lib\site-packages\numpy\__init__.py" (
    start "" "%ROOT%.venv\Scripts\pythonw.exe" -B -X utf8 desk.py
    exit /b 0
)
where pyw >nul 2>nul
if %errorlevel%==0 (
    start "" pyw -3.12 -B -X utf8 desk.py
    exit /b 0
)
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw -B -X utf8 desk.py
    exit /b 0
)
echo No usable Qixi Python environment found. Run tools\check_env.py from the project root.
pause
exit /b 1
