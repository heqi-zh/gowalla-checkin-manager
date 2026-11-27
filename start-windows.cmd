@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 goto plain_python
py -3 -X utf8 manage.py demo
goto finished
:plain_python
python -X utf8 manage.py demo
:finished
if errorlevel 1 goto failed
start "" "http://127.0.0.1:8765/"
exit /b 0
:failed
echo Startup failed. See the error above and the Windows section in README.md.
pause
exit /b 1
