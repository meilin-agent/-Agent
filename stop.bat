@echo off
cd /d "%~dp0"

set "PY="
for %%P in ("D:\Anaconda\python.exe" "C:\Python314\python.exe" "C:\Python313\python.exe" "C:\Python312\python.exe") do (
  if exist %%P if not defined PY set "PY=%%~P"
)
if not defined PY (
  for /f "delims=" %%P in ('where python 2^>nul') do if not defined PY set "PY=%%P"
)

set "PYTHONIOENCODING=utf-8"
set "PYTHONPATH=."
"%PY%" tools\launch.py --status
echo.
echo Stopping...
"%PY%" tools\launch.py --stop
echo Done.
timeout /t 2 >nul
exit
