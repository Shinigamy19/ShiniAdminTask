@echo off
REM ShiniAdminTask Build Script
REM Usage: start.bat [build]

setlocal enabledelayedexpansion

if "%1"=="build" (
    echo Building release version...
    pyinstaller --noconfirm --windowed --icon "assets\shini.ico" ^
        --hidden-import=win32service ^
        --hidden-import=winreg ^
        --hidden-import=psutil ^
        --hidden-import=keyboard ^
        --hidden-import=wmi ^
        --hidden-import=aiohttp ^
        --hidden-import=matplotlib ^
        --hidden-import=PIL ^
        --hidden-import=geoip2 ^
        --hidden-import=yara ^
        --name ShiniAdminTask main.py

    copy assets\shini.ico dist\ShiniAdminTask\shini.ico
    echo.
    echo Build complete! Executable at: dist\ShiniAdminTask\ShiniAdminTask.exe
) else (
    echo Starting development mode...
    echo Press Ctrl+C to stop
    echo.
    python main.py
)

pause
PY