@echo off
rem Launcher of the EditClone engine for cmd and PowerShell on Windows (bin/editclone is the same for sh).
rem All logic is in scripts\launch.py; this file only finds a Python to run it with.
setlocal
set "EM_LAUNCH=%~dp0..\scripts\launch.py"
set "EM_DATA=%EDITCLONE_HOME%"
rem EDITMETRY_*: the product's first name, still read
if "%EM_DATA%"=="" set "EM_DATA=%EDITMETRY_HOME%"
if not "%EM_DATA%"=="" goto data
set "EM_DATA=%USERPROFILE%\.editclone"
if not exist "%EM_DATA%" if exist "%USERPROFILE%\.editmetry" set "EM_DATA=%USERPROFILE%\.editmetry"
:data
if exist "%EM_DATA%\venv\Scripts\python.exe" goto venv
where py >nul 2>nul
if not errorlevel 1 goto pylauncher
where python >nul 2>nul
if not errorlevel 1 goto python
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" goto local312
echo EditClone needs Python 3.10 or newer to set itself up, and none was found. 1>&2
echo ASK THE USER TO RUN: winget install -e --id Python.Python.3.12 --scope user 1>&2
exit /b 2
:venv
"%EM_DATA%\venv\Scripts\python.exe" "%EM_LAUNCH%" %*
exit /b %ERRORLEVEL%
:pylauncher
py -3 "%EM_LAUNCH%" %*
exit /b %ERRORLEVEL%
:python
python "%EM_LAUNCH%" %*
exit /b %ERRORLEVEL%
:local312
"%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%EM_LAUNCH%" %*
exit /b %ERRORLEVEL%
