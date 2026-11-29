@echo off
setlocal
set "CLAUDEBOT_DIR=%~dp0"
if "%~1"=="" (
  set "CLAUDEBOT_DATA=%LOCALAPPDATA%\ClaudeVillageServer"
) else (
  set "CLAUDEBOT_DATA=%~f1"
)
if not exist "%CLAUDEBOT_DATA%" mkdir "%CLAUDEBOT_DATA%"
rem The server list (several servers); the panel links this mod into a new server's Mods folder itself
start "" pythonw "%~dp0admin\admin_panel.py" --servers "%APPDATA%\VintagestoryData\claudebot-servers.json" --data "%CLAUDEBOT_DATA%"
endlocal
