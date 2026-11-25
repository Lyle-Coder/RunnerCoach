@echo off
rem Windows version of sync_python.sh: copy ..\garmin_cn and ..\kernel into the
rem app source set. Run before every build (Gradle does not watch the parent dir).
rem ASCII only: cmd.exe parses .bat files in the OEM codepage.
setlocal
chcp 65001 >nul 2>&1
cd /d "%~dp0"

if exist "app\src\main\python\garmin_cn" rmdir /s /q "app\src\main\python\garmin_cn"
if exist "app\src\main\python\kernel" rmdir /s /q "app\src\main\python\kernel"
if not exist "app\src\main\python" mkdir "app\src\main\python"

xcopy "..\garmin_cn" "app\src\main\python\garmin_cn\" /E /I /Y /Q >nul
if errorlevel 1 (
    echo [x] copy failed
    exit /b 1
)
rem pure-function domain core, shared by app and server
xcopy "..\kernel" "app\src\main\python\kernel\" /E /I /Y /Q >nul
if errorlevel 1 (
    echo [x] kernel copy failed
    exit /b 1
)
rem golden fixtures are desktop-only
if exist "app\src\main\python\kernel\tests" rmdir /s /q "app\src\main\python\kernel\tests"

rem bundled SPA (/next). build output must ride along: code packs only ship
rem *.py, so frontend changes need a real APK rebuild.
if exist "app\src\main\python\garmin_cn\spaweb" rmdir /s /q "app\src\main\python\garmin_cn\spaweb"
if exist "..\server\web\spa\index.html" (
    xcopy "..\server\web\spa" "app\src\main\python\garmin_cn\spaweb\" /E /I /Y /Q >nul
    if errorlevel 1 (
        echo [x] spa copy failed
        exit /b 1
    )
) else (
    echo [!] server\web\spa missing: run npm run build in web\ first
)

for /d /r "app\src\main\python" %%D in (__pycache__) do @if exist "%%D" rmdir /s /q "%%D"

rem selftest runs on desktop only (run.bat selftest); the app never calls it.
rem Shipping ~1900 assertion lines just wastes APK size.
if exist "app\src\main\python\garmin_cn\selftest.py" del /q "app\src\main\python\garmin_cn\selftest.py"

rem contentguard runs at build time only (tools/guard_content.py). Leaving it in
rem the APK would ship the detection keywords for no reason; the runtime never
rem imports it.
if exist "app\src\main\python\garmin_cn\contentguard.py" del /q "app\src\main\python\garmin_cn\contentguard.py"

set N=0
for /f %%F in ('dir /b /s "app\src\main\python\*.py" 2^>nul') do set /a N+=1
echo   staged %N% .py files
