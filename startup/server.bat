@echo off

set "dart_version="
for /f "delims=" %%V in ('uv version --short 2^>nul') do set "dart_version=%%V"

if not exist ".\logs\" (
  mkdir logs
)

echo "Starting webserver: http://localhost:8000/"

REM Start the webserver using uv run (no need to activate venv manually)
uv run manage.py dart
