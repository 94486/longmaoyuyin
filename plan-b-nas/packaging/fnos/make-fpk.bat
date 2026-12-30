@echo off
rem ONE double-click: build the docker image inside WSL, then pack a self-contained .fpk
rem (image tar + ASR models are embedded, so installing the fpk needs no docker build / no network).
rem Usage:
rem   make-fpk.bat                build image + smoke test, then pack
rem   make-fpk.bat --pack-only    skip the image build, pack what is already in .out
rem NOTE: keep ASCII-only with CRLF line endings.
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if "%FNOS_WSL_DISTRO%"=="" set "DISTRO=Debian"
if not "%FNOS_WSL_DISTRO%"=="" set "DISTRO=%FNOS_WSL_DISTRO%"

if /I "%~1"=="--pack-only" goto pack_only

echo ============================================================
echo  1/2  build docker image + smoke test  (WSL: %DISTRO%)
echo ============================================================
where wsl.exe >nul 2>&1
if errorlevel 1 goto no_wsl

wsl.exe -d %DISTRO% -u root bash -c "test -f ./build-image.sh" >nul 2>&1
if errorlevel 1 goto no_script

wsl.exe -d %DISTRO% -u root bash ./build-image.sh --save
if errorlevel 1 goto build_failed

if not exist ".out\dingvoice-nas-image.tar" goto no_image
goto pack

:pack_only
echo [i] --pack-only: skip the image build, reuse .out\dingvoice-nas-image.tar
if not exist ".out\dingvoice-nas-image.tar" goto no_image

:pack
echo.
echo ============================================================
echo  2/2  pack the .fpk (image + models inside)
echo ============================================================
cd /d "%~dp0..\.."

set "PY="
where python >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY where py >nul 2>&1
if not defined PY if not errorlevel 1 set "PY=py -3"
if not defined PY goto no_python

%PY% packaging\fnos\build.py --check --with-image
if errorlevel 1 goto check_failed

%PY% packaging\fnos\build.py --with-image
if errorlevel 1 goto pack_failed

echo.
echo [ok] done. package:
dir /b dist-fpk\*.fpk
echo.
echo      full path: %CD%\dist-fpk
echo.
echo      install: fnOS App Center - Settings - Install manually
start "" "%~dp0..\..\dist-fpk"
pause
exit /b 0

:no_wsl
echo [x] wsl.exe not found. Enable Windows Subsystem for Linux first.
goto fail_pause

:no_script
echo [x] WSL cannot see this folder: %CD%
echo     Put the project on a local drive such as D:/ and retry.
goto fail_pause

:build_failed
echo [x] image build failed. Run this in a cmd window to see the full log:
echo     cd /d %~dp0
echo     bash build-image.sh --save   (inside WSL Debian)
goto fail_pause

:no_image
echo [x] image tar is missing: packaging\fnos\.out\dingvoice-nas-image.tar
echo     run the WSL step and check its output.
goto fail_pause

:no_python
echo [x] Python not found on Windows. Install Python 3.10+ first.
goto fail_pause

:check_failed
echo [x] preflight failed, see the lines marked [x] above.
goto fail_pause

:pack_failed
echo [x] fpk packaging failed. See the log above.

:fail_pause
pause
exit /b 1
