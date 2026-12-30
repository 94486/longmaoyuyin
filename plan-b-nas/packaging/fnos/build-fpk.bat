@echo off
rem Pack the fnOS .fpk from the already-built image. Double-click to run.
rem Full pipeline (build image + pack): make-fpk.bat
rem NOTE: keep ASCII-only with CRLF line endings.
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."

set "PY="
where python >nul 2>&1
if not errorlevel 1 set "PY=python"
if not defined PY where py >nul 2>&1
if not defined PY if not errorlevel 1 set "PY=py -3"
if not defined PY goto no_python

rem Add --with-image by default when an image tar exists and caller did not decide.
set "IMG=--with-image"
echo %* | findstr /i /c:"with-image" >nul
if not errorlevel 1 set "IMG="
echo %* | findstr /i /c:"no-image" >nul
if not errorlevel 1 set "IMG="
if not exist "packaging\fnos\.out\dingvoice-nas-image.tar" set "IMG="
if not defined IMG echo [i] no image flag / no image tar: pack without docker image unless --with-image was passed.

echo ============================================================
echo  1/3  preflight: template / icons / fnpack / models / image
echo ============================================================
%PY% packaging\fnos\build.py --check %IMG% %*
if errorlevel 1 goto check_failed

echo.
echo ============================================================
echo  2/3  pack the .fpk
echo ============================================================
%PY% packaging\fnos\build.py %IMG% %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" goto failed

echo.
echo ============================================================
echo  3/3  done
echo ============================================================
echo [ok] package written to dist-fpk\
dir /b dist-fpk\*.fpk
echo.
echo      full path: %CD%\dist-fpk
echo      install: fnOS App Center - Settings - Install manually
pause
exit /b 0

:no_python
echo [x] Python not found. Install Python 3.10+ and run again.
pause
exit /b 1

:check_failed
echo [x] preflight failed, see the lines marked [x] above.
pause
exit /b 1

:failed
echo [x] packaging failed, exit code %CODE%
pause
exit /b %CODE%
