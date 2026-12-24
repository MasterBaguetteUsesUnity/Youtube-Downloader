@echo off
setlocal EnableExtensions
title YTGrab installer (Windows)
cd /d "%~dp0.."

echo ==============================================
echo   YTGrab installer - Windows
echo ==============================================
echo.

rem ---------- 1. Python 3.10+ ----------
set "PY="
where py >nul 2>nul && py -3 -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && python -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul && set "PY=python"
)
if not defined PY goto :install_python
echo [ok] Python found: %PY%
goto :venv

:install_python
echo [!] Python 3.10 or newer was not found.
where winget >nul 2>nul
if errorlevel 1 goto :python_manual
echo Installing Python 3.12 with winget...
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
echo.
echo Python was installed. CLOSE this window and run install.bat again
echo so that Windows picks up the new PATH.
pause
exit /b 0

:python_manual
echo Please install Python from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH"), then run install.bat again.
pause
exit /b 1

rem ---------- 2. Virtual environment + packages ----------
:venv
if not exist ".venv-win\Scripts\python.exe" (
    echo Creating virtual environment...
    %PY% -m venv .venv-win
    if errorlevel 1 goto :fail
)
echo Installing / updating yt-dlp ...
".venv-win\Scripts\python.exe" -m pip install --upgrade pip >nul 2>nul
".venv-win\Scripts\python.exe" -m pip install --upgrade -r requirements.txt
if errorlevel 1 goto :fail

rem ---------- 3. ffmpeg ----------
set "HAVE_FF="
where ffmpeg >nul 2>nul && where ffprobe >nul 2>nul && set "HAVE_FF=1"
if not defined HAVE_FF if exist "bin\ffmpeg.exe" if exist "bin\ffprobe.exe" set "HAVE_FF=1"
if not defined HAVE_FF if exist "C:\ffmpeg\bin\ffmpeg.exe" set "HAVE_FF=1"
if defined HAVE_FF (
    echo [ok] ffmpeg found
    goto :deno
)
echo [!] ffmpeg not found.
where winget >nul 2>nul
if errorlevel 1 goto :ffmpeg_manual
echo Installing ffmpeg with winget...
winget install -e --id Gyan.FFmpeg --accept-package-agreements --accept-source-agreements
goto :deno

:ffmpeg_manual
echo Download "ffmpeg-release-essentials.zip" from https://www.gyan.dev/ffmpeg/builds/
echo and copy ffmpeg.exe and ffprobe.exe (from its "bin" folder) into:
echo     %CD%\bin
mkdir bin >nul 2>nul

rem ---------- 4. Deno (JavaScript runtime yt-dlp needs for YouTube) ----------
:deno
set "HAVE_DENO="
where deno >nul 2>nul && set "HAVE_DENO=1"
if not defined HAVE_DENO if exist "%USERPROFILE%\.deno\bin\deno.exe" set "HAVE_DENO=1"
if defined HAVE_DENO (
    echo [ok] Deno found
    goto :done
)
echo [!] Deno not found (YouTube downloads need a JavaScript runtime).
where winget >nul 2>nul
if errorlevel 1 (
    echo Install it from https://deno.com  ^(or: winget install DenoLand.Deno^)
    goto :done
)
echo Installing Deno with winget...
winget install -e --id DenoLand.Deno --accept-package-agreements --accept-source-agreements

:done
echo.
echo ---------------- Setup check ----------------
".venv-win\Scripts\python.exe" ytgrab.py --doctor
echo ---------------------------------------------
echo.
echo Done. Start YTGrab by double-clicking windows\run.bat
echo (If something above says "not found" right after a winget install, just
echo  close this window and open run.bat - it will be picked up.)
pause
exit /b 0

:fail
echo.
echo [X] Installation failed - see the messages above.
pause
exit /b 1
