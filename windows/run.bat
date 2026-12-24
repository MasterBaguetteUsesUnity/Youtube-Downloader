@echo off
setlocal EnableExtensions
cd /d "%~dp0.."
if not exist ".venv-win\Scripts\python.exe" (
    echo YTGrab is not installed yet - running the installer first...
    call "%~dp0install.bat"
)
if not exist ".venv-win\Scripts\python.exe" exit /b 1

rem No arguments  -> opens the GUI.
rem With arguments -> command-line mode, e.g.   run.bat "https://youtu.be/ID" -f mp3
".venv-win\Scripts\python.exe" ytgrab.py %*
set "RC=%errorlevel%"
if not "%RC%"=="0" (
    echo.
    echo YTGrab exited with code %RC%.
    pause
)
exit /b %RC%
