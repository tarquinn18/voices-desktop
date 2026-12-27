@echo off
setlocal
cd /d "%~dp0"
set "VOICES_PYTHON=..\artifacts\voices-native-venv\Scripts\python.exe"
if not exist "%VOICES_PYTHON%" if exist "..\..\server\index.ts" set "VOICES_PYTHON=..\..\artifacts\voices-native-venv\Scripts\python.exe"
if not exist "%VOICES_PYTHON%" (
    echo Run setup.ps1 first.
    pause
    exit /b 1
)
"%VOICES_PYTHON%" main.py
if errorlevel 1 pause
