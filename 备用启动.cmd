@echo off
setlocal
cd /d "%~dp0app"
set "TCL_LIBRARY=%~dp0runtime\tcl\tcl8.6"
set "TK_LIBRARY=%~dp0runtime\tcl\tk8.6"
start "" "%~dp0runtime\pythonw.exe" -B -X utf8 desk.py
