@echo off
rem Double-click on Windows: starts furoshiki without Docker (scripts\start_local.py).
rem Needs Python 3.11 or newer from python.org. Close this window to stop.
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
if not errorlevel 1 (set "PY=py -3" & goto run)
python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
if not errorlevel 1 (set "PY=python" & goto run)
echo Python 3.11 以上が見つかりません。https://www.python.org から入れてください（入れるときに「Add python.exe to PATH」にチェック）。
pause
exit /b 1
:run
%PY% scripts\start_local.py %*
if errorlevel 1 pause
