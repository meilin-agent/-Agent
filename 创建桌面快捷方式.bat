@echo off
setlocal
cd /d "%~dp0"
echo Creating desktop shortcut...

powershell -NoProfile -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$sc = $ws.CreateShortcut([Environment]::GetFolderPath('Desktop') + '\客服 Agent.lnk');" ^
  "$sc.TargetPath = '%~dp0一键启动.vbs';" ^
  "$sc.WorkingDirectory = '%~dp0';" ^
  "$sc.IconLocation = 'C:\Windows\System32\shell32.dll,14';" ^
  "$sc.Description = '客服 Agent 一键启动';" ^
  "$sc.Save();" ^
  "Write-Host 'Done'"

echo.
pause
