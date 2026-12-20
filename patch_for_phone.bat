@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================================
echo   BOLT Browser 2.52 Revived - JAR/JAD Patcher for J2ME
echo ============================================================
echo.

if not exist bolt_browser_2.52.jar (
    echo [ERROR] bolt_browser_2.52.jar not found in this folder!
    pause
    exit /b 1
)

set /p SERVER_HOST="Enter your server IP or domain (e.g. 192.168.1.10 or bolt.example.com): "
if "%SERVER_HOST%"=="" (
    echo [ERROR] Server IP or domain cannot be empty!
    pause
    exit /b 1
)

set SOCKET_PORT=1080
set /p INPUT_SPORT="Enter Socket port [default 1080]: "
if not "%INPUT_SPORT%"=="" set SOCKET_PORT=%INPUT_SPORT%

set HTTP_PORT=8080
set /p INPUT_HPORT="Enter HTTP/Video port [default 8080]: "
if not "%INPUT_HPORT%"=="" set HTTP_PORT=%INPUT_HPORT%

set OUT_NAME=bolt_patched.jar
set /p INPUT_OUT="Output JAR filename [default bolt_patched.jar]: "
if not "%INPUT_OUT%"=="" set OUT_NAME=%INPUT_OUT%

echo.
echo Patching bolt_browser_2.52.jar for %SERVER_HOST% (Socket: %SOCKET_PORT%, HTTP: %HTTP_PORT%)...
echo.

python patch_jar.py --input bolt_browser_2.52.jar --output "%OUT_NAME%" --host "%SERVER_HOST%" --socket-port %SOCKET_PORT% --http-port %HTTP_PORT%

if %ERRORLEVEL% NEQ 0 (
    echo.
    echo [ERROR] Patching failed! Make sure Python 3 is installed and in PATH.
    pause
    exit /b %ERRORLEVEL%
)

echo.
echo ============================================================
echo   DONE! Copy the generated .jar and .jad files to your phone!
echo ============================================================
pause
