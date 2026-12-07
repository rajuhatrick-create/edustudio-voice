@echo off
setlocal
cd /d "%~dp0"
set "EDUSTUDIO_PORT=8768"

call :ensure_python
if errorlevel 1 exit /b 1
call :ensure_ffmpeg
if errorlevel 1 exit /b 1

if not exist ".venv\Scripts\python.exe" (
  echo Preparing an isolated EduStudio voice environment.
  %PYTHON_CMD% -m venv --system-site-packages .venv
  if errorlevel 1 (
    echo Could not create the Python environment.
    exit /b 1
  )
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,13) else 1)" >nul 2>&1
if errorlevel 1 (
  echo The existing .venv must use Python 3.10, 3.11, or 3.12.
  echo Rebuild .venv with a supported Python version, then start EduStudio again.
  exit /b 1
)

".venv\Scripts\python.exe" -m pip --version >nul 2>&1
if errorlevel 1 (
  echo Restoring pip in the EduStudio environment.
  ".venv\Scripts\python.exe" -m ensurepip --upgrade
  if errorlevel 1 (
    echo Could not install pip in .venv.
    exit /b 1
  )
)

call :check_render_packages
if errorlevel 1 (
  echo Checking and installing the required EduStudio rendering packages.
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 (
    echo Package installation failed. Check your internet connection and try again.
    exit /b 1
  )
  call :check_render_packages
  if errorlevel 1 (
    echo One or more required EduStudio packages are still missing or have the wrong version.
    exit /b 1
  )
)

call :stop_existing_studio
if errorlevel 1 exit /b 1
echo Prerequisites verified. Starting EduStudio on port %EDUSTUDIO_PORT%.
".venv\Scripts\python.exe" app.py
exit /b %errorlevel%

:ensure_python
set "PYTHON_CMD="
if exist ".venv\Scripts\python.exe" (
  ".venv\Scripts\python.exe" -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,13) else 1)" >nul 2>&1
  if not errorlevel 1 (
    set "PYTHON_CMD=.venv\Scripts\python.exe"
    exit /b 0
  )
)
py -3.12 -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,12) else 1)" >nul 2>&1
if not errorlevel 1 (
  set "PYTHON_CMD=py -3.12"
  exit /b 0
)
py -3.11 -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,11) else 1)" >nul 2>&1
if not errorlevel 1 (
  set "PYTHON_CMD=py -3.11"
  exit /b 0
)
python -c "import sys; sys.exit(0 if (3,10) <= sys.version_info[:2] < (3,13) else 1)" >nul 2>&1
if not errorlevel 1 (
  set "PYTHON_CMD=python"
  exit /b 0
)
where winget >nul 2>&1
if errorlevel 1 goto python_unavailable
echo Installing Python 3.12 for EduStudio.
winget install --id Python.Python.3.12 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto python_install_failed
py -3.12 -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,12) else 1)" >nul 2>&1
if not errorlevel 1 (
  set "PYTHON_CMD=py -3.12"
  exit /b 0
)
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
  "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -c "import sys; sys.exit(0 if sys.version_info[:2] == (3,12) else 1)" >nul 2>&1
  if not errorlevel 1 (
    set PYTHON_CMD="%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    exit /b 0
  )
)
:python_install_failed
echo Python installation failed. Install Python 3.10, 3.11, or 3.12 and try again.
exit /b 1
:python_unavailable
echo Python 3.10, 3.11, or 3.12 is required, and winget is unavailable to install it.
echo Install Python from https://www.python.org/downloads/ and start EduStudio again.
exit /b 1

:ensure_ffmpeg
ffmpeg -version >nul 2>&1
if errorlevel 1 goto install_ffmpeg
ffmpeg -hide_banner -encoders 2>nul | findstr /C:"libx264" >nul
if errorlevel 1 goto install_ffmpeg
ffprobe -version >nul 2>&1
if not errorlevel 1 exit /b 0
:install_ffmpeg
where winget >nul 2>&1
if errorlevel 1 goto ffmpeg_unavailable
echo Installing FFmpeg and ffprobe for video and audio rendering.
winget install --id Gyan.FFmpeg --exact --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto ffmpeg_install_failed
for /f "usebackq delims=" %%P in (`powershell.exe -NoProfile -Command "[Environment]::GetEnvironmentVariable('Path','User')"`) do set "PATH=%PATH%;%%P"
set "PATH=%PATH%;%LOCALAPPDATA%\Microsoft\WinGet\Links"
ffmpeg -version >nul 2>&1
if errorlevel 1 goto ffmpeg_install_failed
ffmpeg -hide_banner -encoders 2>nul | findstr /C:"libx264" >nul
if errorlevel 1 goto ffmpeg_install_failed
ffprobe -version >nul 2>&1
if errorlevel 1 goto ffmpeg_install_failed
exit /b 0
:ffmpeg_install_failed
echo FFmpeg or ffprobe is still unavailable after installation.
echo Restart this window or install FFmpeg from https://ffmpeg.org/download.html.
exit /b 1
:ffmpeg_unavailable
echo FFmpeg and ffprobe are required, but winget is unavailable to install them.
echo Install FFmpeg from https://ffmpeg.org/download.html and add its bin folder to PATH.
exit /b 1

:check_render_packages
".venv\Scripts\python.exe" -c "import importlib.metadata as m, importlib.util as u, pathlib, sys; lines=[x.strip() for x in pathlib.Path('requirements.txt').read_text(encoding='utf-8').splitlines() if x.strip() and not x.lstrip().startswith('#')]; req=[(x.split('==',1)[0].split('[',1)[0],x.split('==',1)[1]) for x in lines if '==' in x]; ok=bool(lines) and len(req)==len(lines) and all(m.version(n)==v for n,v in req) and all(u.find_spec(n) for n in ('kokoro','soundfile','TTS','torch','torchaudio','torchcodec','qwen_tts')); sys.exit(0 if ok else 1)" >nul 2>&1
exit /b %errorlevel%

:stop_existing_studio
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $root=[IO.Path]::GetFullPath('%CD%'); $expected=[IO.Path]::GetFullPath((Join-Path $root '.venv\Scripts\python.exe')); $owners=Get-NetTCPConnection -LocalPort %EDUSTUDIO_PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique; foreach($ownerId in $owners){$status=$null; try{$status=Invoke-RestMethod 'http://127.0.0.1:%EDUSTUDIO_PORT%/api/status' -TimeoutSec 2}catch{}; $process=Get-CimInstance Win32_Process -Filter ('ProcessId = '+$ownerId); if(-not $status -or $null -eq $status.renderer_version -or -not $process -or $process.Name -notin @('python.exe','pythonw.exe') -or -not $process.ExecutablePath -or -not [String]::Equals([IO.Path]::GetFullPath($process.ExecutablePath),$expected,[StringComparison]::OrdinalIgnoreCase) -or $process.CommandLine -notmatch 'app\.py'){Write-Output 'Port 8768 is not owned by this EduStudio copy; leaving it alone.'; exit 1}; Stop-Process -Id $process.ProcessId -Force; Start-Sleep -Seconds 1}; exit 0"
if errorlevel 1 (
  echo Could not safely restart this EduStudio copy. Port %EDUSTUDIO_PORT% was not stopped.
  exit /b 1
)
exit /b 0
