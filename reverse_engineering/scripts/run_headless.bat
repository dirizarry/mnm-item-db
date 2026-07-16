@echo off
REM Drive the analyzed MnM Ghidra project headless (no GUI).
REM Usage:  run_headless.bat [decompile|rename|both] [callee_depth]
REM   decompile (default) is read-only; rename/both write names back into the project.
setlocal
set RE=%~dp0..
set HL=%RE%\ghidra_11.2.1_PUBLIC\support\analyzeHeadless.bat
set PROJ=MnM_ReverseEngineering
set PROG=GameAssembly.dll
set OUT=C:\Users\84dan\Projects\mnm-item-db\client_re\dumps\il2cpp\ghidra_out
set MAP=C:\Users\84dan\Projects\mnm-item-db\client_re\dumps\il2cpp\methods_map.json

set MODE=%1
if "%MODE%"=="" set MODE=decompile
set DEPTH=%2
if "%DEPTH%"=="" set DEPTH=1

set RO=
if "%MODE%"=="decompile" set RO=-readOnly

echo [run_headless] mode=%MODE% depth=%DEPTH% project=%PROJ% program=%PROG%
call "%HL%" "%RE%" %PROJ% -process %PROG% -noanalysis %RO% -scriptPath "%RE%\scripts" -postScript mnm_re.py %MODE% "%OUT%" "%MAP%" %DEPTH%
echo [run_headless] exit=%ERRORLEVEL%
endlocal
