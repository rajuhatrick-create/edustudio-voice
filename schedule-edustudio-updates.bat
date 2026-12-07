@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo EduStudio's Python environment is missing.
  echo Run start-edustudio.bat once, then run this scheduler again.
  pause
  exit /b 1
)

set "EDUSTUDIO_UPDATE_ROOT=%CD%"
set "EDUSTUDIO_UPDATE_PYTHON=%CD%\.venv\Scripts\python.exe"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$root=$env:EDUSTUDIO_UPDATE_ROOT; $python=$env:EDUSTUDIO_UPDATE_PYTHON; $script=Join-Path $root 'update_manager.py'; $arguments=[char]34 + $script + [char]34 + ' --scheduled'; $action=New-ScheduledTaskAction -Execute $python -Argument $arguments -WorkingDirectory $root; $trigger=New-ScheduledTaskTrigger -Daily -At 9am; $principal=New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType Interactive -RunLevel Limited; $settings=New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1); Register-ScheduledTask -TaskName 'EduStudio-Voice Auto Update' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Description 'Checks the EduStudio-Voice GitHub repository daily and applies safe fast-forward updates.' -Force | Out-Null"
if errorlevel 1 (
  echo Could not create the scheduled task. Check Windows Task Scheduler permissions.
  pause
  exit /b 1
)

echo Daily update checks are scheduled for 9:00 AM when you are signed in.
echo Safe updates will be installed automatically; local source changes are never overwritten.
echo Check update-check.log in this folder for results. Restart EduStudio after an update.
pause
exit /b 0