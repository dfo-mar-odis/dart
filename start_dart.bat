@echo off

if not exist ".\logs\" (
  mkdir logs
)
if exist "logs\start_dart.log" del "logs\start_dart.log"

REM Install uv if not already present, do this early so we can use uv to manage version numbers
where uv >NUL 2>&1
if ERRORLEVEL 1 (
  echo Installing uv...
  powershell -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  REM Refresh PATH so uv is available in this session
  set "PATH=%USERPROFILE%\.local\bin;%PATH%"
)

REM Check if a branch name is passed as an argument, otherwise default to master
if "%~1"=="" (
  set master_branch=master
) else (
  set master_branch=%~1
)

set "dart_version="
for /f "delims=" %%V in ('uv version --short 2^>nul') do set "dart_version=%%V"

if not defined dart_version (
    if exist "version.txt" (
      if exist ".env" (
        set /p dart_version=<version.txt
      ) else (
        set dart_version=-1
      )
    ) else (
      set dart_version=-1
    )
)

echo ============================================ >> logs/start_dart.log
echo Version: %dart_version% >> logs/start_dart.log
echo ============================================ >> logs/start_dart.log

REM if this is not a git repo, and the application was installed from zip file we just want to run 
REM    the update script to install python libraries and create the local DB
REM if this is a cloned version of the git repo we want to pull from master, then run the update

call .\startup\git_update.bat %master_branch%

REM Check to see if the user has access to github.com to see if the user has an internet connection
REM     If they don't have an internet conection just start the server, if they do, run the update script

curl.exe -Is https://github.com >NUL 2>&1
if ERRORLEVEL 1 (
    echo "No internet connection. Skipping update." >> logs/start_dart.log
    call .\startup\server.bat
) else (
    echo "Updating Application" >> logs/start_dart.log
    git pull origin %master_branch% >> logs/start_dart.log
    call .\startup\update.bat
)
