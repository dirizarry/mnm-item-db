@echo off
REM Launch Ghidra for MnM Reverse Engineering

echo ====================================
echo  Launching Ghidra
echo ====================================
echo.

REM Check if Java is installed
java -version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Java is not installed or not in PATH!
    echo.
    echo Please install Java 17+ first.
    echo See INSTALL_JAVA.md for instructions.
    echo.
    pause
    exit /b 1
)

echo Java detected. Starting Ghidra...
echo.

cd /d "%~dp0ghidra_11.2.1_PUBLIC"

if not exist "ghidraRun.bat" (
    echo ERROR: ghidraRun.bat not found!
    echo.
    echo Make sure Ghidra is extracted in:
    echo %~dp0ghidra_11.2.1_PUBLIC
    echo.
    pause
    exit /b 1
)

REM Launch Ghidra
call ghidraRun.bat

echo.
echo Ghidra closed.
pause
