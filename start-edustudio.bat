@echo off
cd /d "%~dp0"
set "EDUSTUDIO_PORT=8768"
if not exist ".venv\Scripts\python.exe" (
  echo Preparing an isolated EduStudio voice environment.
  python -m venv --system-site-packages .venv
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -c "import importlib.util,sys; sys.exit(0 if importlib.util.find_spec('kokoro') and importlib.util.find_spec('soundfile') and importlib.util.find_spec('TTS') and importlib.util.find_spec('torch') and importlib.util.find_spec('torchaudio') and importlib.util.find_spec('torchcodec') else 1)"
if errorlevel 1 (
  echo Installing local narration and voice-cloning dependencies. This happens only once.
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
  if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" app.py
