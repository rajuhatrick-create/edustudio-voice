"""EduStudio Scene Studio: local script-to-video builder; no cloud APIs."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from functools import lru_cache
import base64, binascii, importlib.util, json, mimetypes, os, re, secrets, shutil, subprocess, sys, tempfile, threading, time
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse, unquote
from urllib.request import Request, urlopen
import update_manager

ROOT = Path(__file__).parent
STATIC = ROOT / "static"
DATA = ROOT / "data"
MEDIA = ROOT / "media" / "studio"
PROJECT = DATA / "project.json"
HOST, PORT = "127.0.0.1", int(os.environ.get("EDUSTUDIO_PORT", "8766"))
RENDERER_VERSION = 9
KOKORO_BASE_SPEED = 0.84
KOKORO_BASE_WPM = 137.0
KOKORO_SAMPLE_RATE = 24000
FORMULA_PAUSE_SECONDS = 1
AUDIO_EDGE_FADE_SECONDS = 0.008
MAX_AUDIO_UPLOAD = 20 * 1024 * 1024
VOICE_WORKER_HOST, VOICE_WORKER_PORT = "127.0.0.1", int(os.environ.get("EDUSTUDIO_VOICE_WORKER_PORT", "8769"))
VOICE_WORKER_ID = "edustudio-voice-worker-v1"
VOICE_WORKER_TIMEOUT = 1800
MIN_VOICE_REFERENCE_SECONDS = 5
MAX_VOICE_REFERENCE_SECONDS = 30
VOICE_REFERENCE_PATH = "media/studio/voices/custom-speaker.wav"
VOICE_DESIGN_REFERENCE_TEXT = "Hello, and welcome to EduStudio. Today, we will explore a fascinating idea in science."
VOICE_DESIGN_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
VOICE_CLONE_MODEL = "Qwen/Qwen3-TTS-12Hz-1.7B-Base"
VOICE_DESIGN_PROMPT_MAX = 600
_QWEN_MODEL = None
_QWEN_MODEL_ID = ""
_QWEN_CLONE_PROMPTS = {}
VOICE_CHOICES = {
    "af_heart": {"label": "Warm presenter — American English", "lang_code": "a"},
    "af_bella": {"label": "Clear presenter — American English", "lang_code": "a"},
    "am_adam": {"label": "Warm presenter — American English (male)", "lang_code": "a"},
    "bf_emma": {"label": "Clear presenter — British English", "lang_code": "b"},
}
MUSIC_FORMATS = {
    "mpeg": "mp3", "mp3": "mp3", "wav": "wav", "x-wav": "wav",
    "mp4": "m4a", "x-m4a": "m4a", "aac": "aac", "ogg": "ogg",
    "webm": "webm", "flac": "flac",
}
VOICE_FORMATS = {**MUSIC_FORMATS, "wave": "wav"}
RENDER_LOCK = threading.Lock()
VOICE_LOCK = threading.Lock()
UPDATE_LOCK = threading.Lock()
STATE = {"rendering": False, "stage": "Ready", "error": ""}
MAX_BODY = 40 * 1024 * 1024
TRANSITION_SECONDS = 1.5
TRANSITION_FPS = 24
TRANSITION_EFFECTS = {"dissolve": "fade", "slide": "slideleft"}
DEFAULT_TRANSITION_STYLE = "dissolve"

def ensure_dirs():
    for path in (DATA, MEDIA, MEDIA / "images", MEDIA / "segments", MEDIA / "voices", ROOT / "models"):
        path.mkdir(parents=True, exist_ok=True)

def default_voice_settings():
    return {"voice": "af_heart", "pace_wpm": 137, "ambient_enabled": True,
            "ambient_path": "", "music_volume": 0.12, "voice_engine": "kokoro",
            "speaker_path": "", "speaker_name": "", "voice_permission_confirmed": False,
            "xtts_license_accepted": False, "voice_design_path": "",
            "voice_design_prompt": "", "voice_design_name": "My prompt narrator"}

def validate_voice_design_prompt(prompt):
    prompt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(prompt)).strip()
    if not prompt:
        raise ValueError("Describe the voice you want to create.")
    if len(prompt) > VOICE_DESIGN_PROMPT_MAX:
        raise ValueError(f"Voice descriptions must be {VOICE_DESIGN_PROMPT_MAX} characters or fewer.")
    return prompt

def clean_voice_settings(settings):
    settings = settings if isinstance(settings, dict) else {}
    voice = str(settings.get("voice", "af_heart"))
    if voice not in VOICE_CHOICES:
        voice = "af_heart"
    try:
        pace = max(135, min(140, int(settings.get("pace_wpm", 137))))
    except (TypeError, ValueError):
        pace = 137
    try:
        volume = max(0.0, min(0.2, float(settings.get("music_volume", 0.12))))
    except (TypeError, ValueError):
        volume = 0.12
    ambient_path = str(settings.get("ambient_path", "")).replace("\\", "/")
    allowed_paths = {f"media/studio/ambient-track.{ext}" for ext in set(MUSIC_FORMATS.values())}
    if ambient_path not in allowed_paths or not (ROOT / ambient_path).is_file():
        ambient_path = ""
    speaker_path = str(settings.get("speaker_path", "")).replace("\\", "/")
    if speaker_path != VOICE_REFERENCE_PATH or not (ROOT / speaker_path).is_file():
        speaker_path = ""
    speaker_name = re.sub(r"[\r\n\x00-\x1f]", " ", str(settings.get("speaker_name", ""))).strip()[:100]
    voice_permission_confirmed = bool(settings.get("voice_permission_confirmed", False))
    xtts_license_accepted = bool(settings.get("xtts_license_accepted", False))
    voice_design_path = str(settings.get("voice_design_path", "")).replace("\\", "/")
    voice_design_file = (ROOT / voice_design_path).resolve()
    if (not re.fullmatch(r"media/studio/voices/prompt-[a-f0-9]{16}\.wav", voice_design_path)
            or not voice_design_file.is_file()
            or not voice_design_file.is_relative_to((ROOT / "media" / "studio" / "voices").resolve())):
        voice_design_path = ""
    voice_design_prompt = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(settings.get("voice_design_prompt", ""))).strip()[:VOICE_DESIGN_PROMPT_MAX]
    voice_design_name = re.sub(r"[\r\n\x00-\x1f]", " ", str(settings.get("voice_design_name", "My prompt narrator"))).strip()[:100]
    if not voice_design_name:
        voice_design_name = "My prompt narrator"
    if settings.get("voice_engine") == "qwen" and voice_design_path and voice_design_prompt:
        voice_engine = "qwen"
    elif (settings.get("voice_engine") == "xtts" and speaker_path
          and voice_permission_confirmed and xtts_license_accepted):
        voice_engine = "xtts"
    else:
        voice_engine = "kokoro"
    return {"voice": voice, "pace_wpm": pace,
            "ambient_enabled": bool(settings.get("ambient_enabled", True)),
            "ambient_path": ambient_path, "music_volume": round(volume, 3),
            "voice_engine": voice_engine, "speaker_path": speaker_path,
            "speaker_name": speaker_name, "voice_permission_confirmed": voice_permission_confirmed,
            "xtts_license_accepted": xtts_license_accepted, "voice_design_path": voice_design_path,
            "voice_design_prompt": voice_design_prompt, "voice_design_name": voice_design_name}

def blank_project():
    return {"title": "Untitled lesson", "script": "", "scenes": [],
            "voice_settings": default_voice_settings()}

def load_project():
    ensure_dirs()
    if PROJECT.exists():
        try:
            project = json.loads(PROJECT.read_text(encoding="utf-8"))
            if isinstance(project, dict):
                project["voice_settings"] = clean_voice_settings(project.get("voice_settings"))
                return project
        except (ValueError, OSError):
            pass
    return blank_project()

def save_project(project):
    clean = {"title": str(project.get("title", "Untitled lesson"))[:180],
             "script": str(project.get("script", ""))[:200000], "scenes": [],
             "voice_settings": clean_voice_settings(project.get("voice_settings"))}
    for i, scene in enumerate(project.get("scenes", [])[:80]):
        sid = re.sub(r"[^a-zA-Z0-9_-]", "", str(scene.get("id", "")))[:48] or f"scene-{i+1}"
        clean["scenes"].append({"id": sid, "title": str(scene.get("title", f"Scene {i+1}"))[:180],
            "narration": str(scene.get("narration", ""))[:30000],
            "extra_narration": str(scene.get("extra_narration", ""))[:30000],
            "visual_note": str(scene.get("visual_note", ""))[:1600],
            "image_path": str(scene.get("image_path", ""))[:300]})
    PROJECT.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    return clean

def reset_project():
    if not RENDER_LOCK.acquire(blocking=False):
        raise RuntimeError("Wait for the current video render to finish before starting a new project.")
    if not VOICE_LOCK.acquire(blocking=False):
        RENDER_LOCK.release()
        raise RuntimeError("Wait for voice generation to finish before starting a new project.")
    try:
        voice_settings = load_project().get("voice_settings", default_voice_settings())
        voice_settings["ambient_path"] = ""
        for folder in (MEDIA / "images", MEDIA / "segments"):
            if folder.is_symlink():
                folder.unlink()
            elif folder.exists():
                shutil.rmtree(folder)
            folder.mkdir(parents=True, exist_ok=True)
        generated_files = [MEDIA / "voice-preview.wav", *MEDIA.glob("lesson-video*.mp4"),
                           *MEDIA.glob("ambient-track.*")]
        for path in generated_files:
            if path.is_file() or path.is_symlink():
                path.unlink(missing_ok=True)
        project = blank_project()
        project["voice_settings"] = voice_settings
        STATE.update(rendering=False, stage="Ready", error="")
        return save_project(project)
    finally:
        VOICE_LOCK.release()
        RENDER_LOCK.release()

def scene_narration_text(scene):
    parts = [str(scene.get(key, "")).strip() for key in ("narration", "extra_narration")]
    return "\n\n".join(part for part in parts if part)

def preserve_scene_images(scenes, previous_scenes):
    previous = {}
    for scene in previous_scenes if isinstance(previous_scenes, list) else []:
        if not isinstance(scene, dict):
            continue
        key = (str(scene.get("id", "")), re.sub(r"\s+", " ", str(scene.get("title", ""))).strip().casefold())
        if key[0] and scene.get("image_path"):
            previous[key] = scene["image_path"]
    for scene in scenes:
        key = (str(scene.get("id", "")), re.sub(r"\s+", " ", str(scene.get("title", ""))).strip().casefold())
        if not scene.get("image_path") and key in previous:
            scene["image_path"] = previous[key]
    return scenes

def audio_timeline_entries(scene_audio_files, transition_silence=None):
    entries = []
    for index, audio_file in enumerate(scene_audio_files):
        entries.append(str(audio_file))
        if transition_silence and index < len(scene_audio_files) - 1:
            entries.append(str(transition_silence))
    return entries

def speech_cleanup(text):
    text = re.sub(r"\[[^\]]*\]", " ", text)
    text = re.sub(r"\\(?:text|mathrm|mathbf|ce)\s*\{([^{}]*)\}", r"\1", text)
    text = text.replace("$$", " ").replace("$", " ")
    text = re.sub(r"([A-Za-z])_\{?([A-Za-z0-9]+)\}?", r"\1\2", text)
    text = re.sub(r"([A-Za-z0-9])\^\{?([A-Za-z0-9]+)\}?", r"\1\2", text)
    text = re.sub(r"\\(?:rightarrow|to)", " to ", text)
    text = re.sub(r"\\(?:times)", " times ", text)
    text = re.sub(r"([A-Za-z0-9])\s*\*\s*([A-Za-z0-9])", r"\1 times \2", text)
    text = text.replace("\\", " ").replace("{", " ").replace("}", " ")
    text = re.sub(r"[_#`]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()

ELEMENT_SYMBOLS = frozenset("H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og".split())
NUMBER_WORDS = {"1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
                "6": "six", "7": "seven", "8": "eight", "9": "nine", "0": "zero"}
MATH_TERM = r"(?:[a-z][A-Z][A-Za-z0-9]*|[A-Za-z]_[A-Za-z0-9]+|[A-Za-z]\d+|[A-Z]|\d+(?:\.\d+)?)"
MATH_OPERATOR = r"(?:(?i:times|plus|minus|divided\s+by|over)|[×+−*/])"
EQUATION_RE = re.compile(
    rf"(?<![A-Za-z0-9]){MATH_TERM}\s*(?:=|≈|≠|≤|≥|(?i:equals?)\b|(?i:is\s+equal\s+to))\s*"
    rf"{MATH_TERM}(?:(?:\s*{MATH_OPERATOR}\s*|\s+){MATH_TERM})*(?![A-Za-z0-9])")
CHEMICAL_FORMULA_RE = re.compile(r"(?<![A-Za-z0-9])(?:[A-Z][a-z]?\d*){2,}(?![A-Za-z0-9])")

def chemical_formula_speech(formula):
    groups = re.findall(r"([A-Z][a-z]?)(\d*)", formula)
    if len(groups) < 2 or any(symbol not in ELEMENT_SYMBOLS for symbol, _ in groups):
        return ""
    spoken = []
    for symbol, count in groups:
        spoken.extend(symbol.upper())
        if count:
            spoken.append(NUMBER_WORDS.get(count, count))
    return " ".join(spoken)

def normalize_formula(formula):
    chemical = chemical_formula_speech(formula)
    if chemical:
        return chemical
    text = re.sub(r"([a-z][A-Z]\d*)\s+(?=[a-z][A-Z]\d*\b)", r"\1 times ", formula)
    text = re.sub(r"([a-z])([A-Z])0(?=\b)", r"\1 \2 naught", text)
    text = re.sub(r"([a-z])([A-Z])(?=\b)", r"\1 \2", text)
    text = re.sub(r"_([A-Za-z0-9]+)", r" sub \1", text)
    for symbol, spoken in (("=", " equals "), ("≈", " approximately equals "),
                           ("≠", " does not equal "), ("≤", " is less than or equal to "),
                           ("≥", " is greater than or equal to "), ("×", " times "),
                           ("*", " times "), ("/", " divided by "), ("+", " plus "),
                           ("−", " minus "), ("^", " to the power of ")):
        text = text.replace(symbol, spoken)
    return re.sub(r"\s+", " ", text).strip()

def narration_segments(text):
    text = speech_cleanup(text)
    matches = list(EQUATION_RE.finditer(text))
    for match in CHEMICAL_FORMULA_RE.finditer(text):
        if not chemical_formula_speech(match.group()):
            continue
        if any(match.start() < end and match.end() > start for start, end in
               ((item.start(), item.end()) for item in matches)):
            continue
        matches.append(match)
    matches.sort(key=lambda item: item.start())
    segments, position = [], 0
    for match in matches:
        if position < match.start():
            segments.append((text[position:match.start()], False))
        segments.append((normalize_formula(match.group()), True))
        position = match.end()
    if position < len(text):
        segments.append((text[position:], False))
    return [(piece.strip(), formula) for piece, formula in segments if piece.strip()]

def parse_script(script):
    # Supports scripts with SCENE headings and [VISUAL]/PRESENTER labels.
    pattern = re.compile(r"\bSCENE\s+(\d+)\s*[—–\-�:]\s*(.*?)\s*\(\s*(\d{1,2}:\d{2})\s*[—–\-�]+\s*(\d{1,2}:\d{2})\s*\)", re.I)
    matches = list(pattern.finditer(script))
    scenes = []
    if matches:
        prefix = script[:matches[0].start()]
        lead = []
        for m in re.finditer(r'PRESENTER:\s*["“](.*?)(?=\[VISUAL\]|\bSCENE\s+\d+|PRESENTER:|$)', prefix, re.S):
            spoken = speech_cleanup(m.group(1).strip().rstrip('"“” '))
            if spoken: lead.append(spoken)
        lead_visuals = []
        for m in re.finditer(r"\[VISUAL\]\s*(.*?)(?=\[(?:VISUAL|EQUATION|PAUSE|CBSE|JEE|NEET)|\bSCENE\s+\d+|PRESENTER:|$)", prefix, re.I | re.S):
            note = re.sub(r"\s+", " ", m.group(1)).strip(" .\n\t")
            if note: lead_visuals.append(note[:600])
        if lead:
            scenes.append({"id": "scene-intro", "title": "Opening & episode title",
                "narration": " ".join(lead), "visual_note": "\n".join(lead_visuals[:4]), "image_path": ""})
        for i, match in enumerate(matches):
            end = matches[i+1].start() if i+1 < len(matches) else len(script)
            body = script[match.end():end]
            speaker = []
            for m in re.finditer(r'PRESENTER:\s*["“](.*?)(?=\[VISUAL\]|\bSCENE\s+\d+|PRESENTER:|$)', body, re.S):
                speech = m.group(1).strip().rstrip('"“” ')
                speech = speech_cleanup(speech)
                if speech: speaker.append(speech)
            if not speaker:
                for m in re.finditer(r"(?:Narrator|Presenter):\s*(.*?)(?=\bSCENE\s+\d+|\[VISUAL\]|\[EQUATION\]|$)", body, re.I | re.S):
                    text = speech_cleanup(m.group(1))
                    if text: speaker.append(text)
            visuals = []
            for m in re.finditer(r"\[VISUAL\]\s*(.*?)(?=\[(?:VISUAL|EQUATION|PAUSE|CBSE|JEE|NEET)|\bSCENE\s+\d+|PRESENTER:|$)", body, re.I | re.S):
                note = re.sub(r"\s+", " ", m.group(1)).strip(" .\n\t")
                if note: visuals.append(note[:600])
            scenes.append({"id": f"scene-{int(match.group(1)):02d}",
                "title": re.sub(r"\s+", " ", match.group(2)).strip(" -–—"),
                "narration": " ".join(speaker), "visual_note": "\n".join(visuals[:4]), "image_path": ""})
    if not scenes:
        chunks = [c.strip() for c in re.split(r"\n\s*\n", script) if c.strip()]
        clean = [speech_cleanup(c) for c in chunks]
        clean = [c for c in clean if c and not c.upper().startswith(("EPISODE", "SERIES", "DURATION", "CURRICULUM", "PRODUCTION LEGEND"))]
        for i, text in enumerate(clean[:30]):
            scenes.append({"id": f"scene-{i+1:02d}", "title": f"Scene {i+1}", "narration": text[:5000], "visual_note": "", "image_path": ""})
    return scenes

def import_project(script, title, previous_scenes=None):
    scenes = preserve_scene_images(parse_script(script), previous_scenes)
    title = re.sub(r"\s+", " ", str(title or "Untitled lesson")).strip()[:180] or "Untitled lesson"
    settings = load_project().get("voice_settings", default_voice_settings())
    return save_project({"title": title, "script": script, "scenes": scenes, "voice_settings": settings})

def run(command, cwd=None, timeout=900):
    result = subprocess.run(command, cwd=cwd or ROOT, text=True, capture_output=True,
        encoding="utf-8", errors="replace", timeout=timeout)
    if result.returncode:
        raise RuntimeError((result.stderr or result.stdout or "Local video rendering failed")[-1200:])
    return result.stdout.strip()

def probe_duration(ffprobe, media):
    value = run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(media)], timeout=40)
    return max(1.0, float(value or 1.0))

def probe_video_duration(ffprobe, media):
    value = run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(media)], timeout=40)
    return max(1.0, float(value or probe_duration(ffprobe, media)))

def clean_transition_style(style):
    return style if isinstance(style, str) and style in TRANSITION_EFFECTS else DEFAULT_TRANSITION_STYLE

def transition_filter_graph(style, duration=TRANSITION_SECONDS):
    """Build a local per-frame interpolation filter between storyboard images."""
    size = f"{duration:.3f}"
    normalize = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=0x070d24,setsar=1,format=yuv420p,settb=AVTB,setpts=PTS-STARTPTS"
    effect = TRANSITION_EFFECTS[clean_transition_style(style)]
    return f"[0:v]{normalize}[a];[1:v]{normalize}[b];[a][b]xfade=transition={effect}:duration={size}:offset=0,format=yuv420p[v]"

def render_transition(ffmpeg, left_image, right_image, target, duration=TRANSITION_SECONDS,
                      style=DEFAULT_TRANSITION_STYLE):
    size = f"{duration:.3f}"
    graph = transition_filter_graph(style, duration)
    run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
         "-loop", "1", "-framerate", "24", "-t", size, "-i", str(left_image),
         "-loop", "1", "-framerate", "24", "-t", size, "-i", str(right_image),
         "-filter_complex", graph, "-map", "[v]", "-an",
         "-t", size, "-r", str(TRANSITION_FPS), "-c:v", "libx264", "-preset", "ultrafast",
         "-movflags", "+faststart", str(target)], timeout=180)

def decode_voice_reference(data_url):
    match = re.fullmatch(r"data:audio/([a-z0-9.+-]+);base64,([A-Za-z0-9+/=]+)", str(data_url), re.I)
    if not match or match.group(1).lower() not in VOICE_FORMATS:
        raise ValueError("Choose an MP3, WAV, M4A, AAC, OGG, WEBM, or FLAC voice sample.")
    try:
        payload = base64.b64decode(match.group(2), validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("The uploaded voice sample could not be decoded.") from exc
    if not payload:
        raise ValueError("The uploaded voice sample is empty.")
    if len(payload) > MAX_AUDIO_UPLOAD:
        raise ValueError("Voice samples must be under 20 MB.")
    return VOICE_FORMATS[match.group(1).lower()], payload

def voice_reference_duration(ffprobe, media):
    value = run([ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(media)], timeout=40)
    return float(value or 0)

def store_voice_reference(data_url, filename):
    extension, payload = decode_voice_reference(data_url)
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise RuntimeError("Install FFmpeg locally before uploading a voice sample.")
    folder = MEDIA / "voices"
    folder.mkdir(parents=True, exist_ok=True)
    token = os.urandom(8).hex()
    uploaded = folder / f"voice-upload-{token}.{extension}"
    normalized = folder / f"voice-normalized-{token}.wav"
    target = ROOT / VOICE_REFERENCE_PATH
    try:
        uploaded.write_bytes(payload)
        duration = voice_reference_duration(ffprobe, uploaded)
        validate_voice_reference_duration(duration)
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(uploaded),
             "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(KOKORO_SAMPLE_RATE),
             "-c:a", "pcm_s16le", str(normalized)], timeout=120)
        normalized.replace(target)
    finally:
        uploaded.unlink(missing_ok=True)
        normalized.unlink(missing_ok=True)
    safe_name = re.sub(r"[\r\n\x00-\x1f]", " ", re.split(r"[\\/]", str(filename))[-1]).strip()[:100]
    return {"speaker_path": VOICE_REFERENCE_PATH, "speaker_name": safe_name or "Uploaded voice"}

def validate_voice_reference_duration(duration):
    if duration < MIN_VOICE_REFERENCE_SECONDS or duration > MAX_VOICE_REFERENCE_SECONDS:
        raise ValueError("Use a clear, single-speaker voice sample between 5 and 30 seconds long.")

@lru_cache(maxsize=2)
def kokoro_pipeline(lang_code):
    os.environ.setdefault("HF_HOME", str(ROOT / "models" / "huggingface"))
    try:
        from kokoro import KPipeline
    except ImportError as exc:
        raise RuntimeError("The local Kokoro voice engine is missing. Close EduStudio and reopen start-edustudio.bat to install it.") from exc
    return KPipeline(lang_code=lang_code, repo_id="hexgrad/Kokoro-82M", device="cpu")

def smooth_audio_chunk(samples, sample_rate=KOKORO_SAMPLE_RATE):
    import numpy as np

    values = np.asarray(samples, dtype=np.float32).reshape(-1).copy()
    fade_length = min(round(sample_rate * AUDIO_EDGE_FADE_SECONDS), values.size // 2)
    if fade_length:
        fade = np.linspace(0.0, 1.0, fade_length, dtype=np.float32)
        values[:fade_length] *= fade
        values[-fade_length:] *= fade[::-1]
    return values

def render_kokoro_voice(text, wave, voice_settings):
    import numpy as np
    import soundfile as sf

    settings = clean_voice_settings(voice_settings)
    profile = VOICE_CHOICES[settings["voice"]]
    speed = KOKORO_BASE_SPEED * settings["pace_wpm"] / KOKORO_BASE_WPM
    with VOICE_LOCK:
        if STATE["rendering"] and not kokoro_pipeline.cache_info().currsize:
            STATE["stage"] = "Loading local Kokoro voice; first load may take a few minutes"
        pipeline = kokoro_pipeline(profile["lang_code"])
        with sf.SoundFile(str(wave), "w", samplerate=KOKORO_SAMPLE_RATE, channels=1, subtype="PCM_16") as output:
            for segment, is_formula in narration_segments(text):
                if is_formula:
                    output.write(np.zeros(FORMULA_PAUSE_SECONDS * KOKORO_SAMPLE_RATE, dtype=np.float32))
                for _, _, audio in pipeline(segment, voice=settings["voice"], speed=speed):
                    samples = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
                    samples = np.asarray(samples, dtype=np.float32).reshape(-1)
                    if samples.size:
                        output.write(smooth_audio_chunk(samples, KOKORO_SAMPLE_RATE))
                if is_formula:
                    output.write(np.zeros(FORMULA_PAUSE_SECONDS * KOKORO_SAMPLE_RATE, dtype=np.float32))
    return f"Kokoro neural voice — {profile['label']}"

def split_tts_text(text, max_characters=220):
    chunks = []
    current = ""
    for sentence in re.split(r"(?<=[.!?])\s+", str(text).strip()):
        for word in sentence.split():
            candidate = f"{current} {word}".strip()
            if current and len(candidate) > max_characters:
                chunks.append(current)
                current = word
            else:
                current = candidate
    if current:
        chunks.append(current)
    return chunks

def audio_tempo_for_pace(frame_count, sample_rate, word_count, pace_wpm):
    if frame_count <= 0 or word_count <= 0 or sample_rate <= 0 or pace_wpm <= 0:
        return 1.0
    audio_seconds = frame_count / sample_rate
    target_seconds = word_count * 60 / pace_wpm
    return max(0.5, min(2.0, audio_seconds / target_seconds))

def qwen_pipeline(model_id):
    global _QWEN_MODEL, _QWEN_MODEL_ID
    if _QWEN_MODEL is not None and _QWEN_MODEL_ID == model_id:
        return _QWEN_MODEL
    if _QWEN_MODEL is not None:
        _QWEN_MODEL = None
        _QWEN_MODEL_ID = ""
        _QWEN_CLONE_PROMPTS.clear()
        import gc
        gc.collect()
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass
    os.environ.setdefault("HF_HOME", str(ROOT / "models" / "huggingface"))
    try:
        import torch
        from qwen_tts import Qwen3TTSModel
    except ImportError as exc:
        raise RuntimeError("The local prompt-voice runtime is missing. Close EduStudio and reopen start-edustudio.bat to install it.") from exc
    if torch.cuda.is_available():
        device = "cuda:0"
        try:
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        except (AttributeError, RuntimeError):
            dtype = torch.float16
    else:
        device, dtype = "cpu", torch.float32
    try:
        _QWEN_MODEL = Qwen3TTSModel.from_pretrained(model_id, device_map=device, dtype=dtype)
    except Exception as exc:
        raise RuntimeError(f"The local Qwen voice model could not load ({type(exc).__name__}). Check available memory, model download access, and models/voice-worker.log.") from exc
    _QWEN_MODEL_ID = model_id
    return _QWEN_MODEL

def qwen_model_loaded():
    return _QWEN_MODEL is not None

def qwen_model_id():
    return _QWEN_MODEL_ID

def create_prompt_voice_local(prompt, target):
    import numpy as np
    import soundfile as sf

    prompt = validate_voice_design_prompt(prompt)
    target = Path(target).resolve()
    voice_folder = (MEDIA / "voices").resolve()
    if not target.is_relative_to(voice_folder) or not re.fullmatch(r"prompt-[a-f0-9]{16}\.wav", target.name):
        raise ValueError("Generated voice samples must use a safe filename inside local voice storage.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with VOICE_LOCK:
        try:
            model = qwen_pipeline(VOICE_DESIGN_MODEL)
            wavs, sample_rate = model.generate_voice_design(
                text=VOICE_DESIGN_REFERENCE_TEXT, language="English", instruct=prompt)
            samples = wavs[0] if isinstance(wavs, (list, tuple)) else wavs
            if hasattr(samples, "detach"):
                samples = samples.detach().cpu().numpy()
            samples = np.asarray(samples, dtype=np.float32).reshape(-1)
            if not samples.size or not 8000 <= int(sample_rate) <= 96000:
                raise RuntimeError("The local voice model returned an empty or invalid audio sample.")
            sf.write(str(target), samples, int(sample_rate), subtype="PCM_16")
        except Exception:
            target.unlink(missing_ok=True)
            raise
    return {"voice_design_path": target.relative_to(ROOT).as_posix(),
            "voice": "Qwen3-TTS prompt-designed voice"}

def render_qwen_voice(text, wave, voice_settings):
    import numpy as np
    import soundfile as sf

    settings = clean_voice_settings(voice_settings)
    if settings["voice_engine"] != "qwen":
        raise RuntimeError("Create and save a prompt-designed voice before using it.")
    reference = (ROOT / settings["voice_design_path"]).resolve()
    if not reference.is_file() or not reference.is_relative_to((MEDIA / "voices").resolve()):
        raise RuntimeError("The saved prompt-designed voice sample is missing. Create the voice again.")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("FFmpeg is required to pace the prompt-designed voice.")
    wave.parent.mkdir(parents=True, exist_ok=True)
    with VOICE_LOCK:
        model = qwen_pipeline(VOICE_CLONE_MODEL)
        key = (str(reference), reference.stat().st_mtime_ns)
        if key not in _QWEN_CLONE_PROMPTS:
            _QWEN_CLONE_PROMPTS.clear()
            _QWEN_CLONE_PROMPTS[key] = model.create_voice_clone_prompt(
                ref_audio=str(reference), ref_text=VOICE_DESIGN_REFERENCE_TEXT)
        clone_prompt = _QWEN_CLONE_PROMPTS[key]
        with tempfile.TemporaryDirectory(prefix="qwen-pace-", dir=wave.parent) as temp_dir:
            raw_wave = Path(temp_dir) / "speech.wav"
            paced_wave = Path(temp_dir) / "paced-speech.wav"
            pause_positions = []
            word_count = 0
            raw_frames = 0
            sample_rate = None
            raw = None
            try:
                for segment, is_formula in narration_segments(text):
                    if is_formula:
                        pause_positions.append(raw_frames)
                    word_count += len(segment.split())
                    for chunk in split_tts_text(segment, max_characters=400):
                        results, generated_rate = model.generate_voice_clone(
                            text=chunk, language="English", voice_clone_prompt=clone_prompt)
                        samples = results[0] if isinstance(results, (list, tuple)) else results
                        if hasattr(samples, "detach"):
                            samples = samples.detach().cpu().numpy()
                        samples = smooth_audio_chunk(samples, int(generated_rate))
                        if not samples.size:
                            continue
                        if sample_rate is None:
                            sample_rate = int(generated_rate)
                            raw = sf.SoundFile(str(raw_wave), "w", samplerate=sample_rate,
                                               channels=1, subtype="PCM_16")
                        elif int(generated_rate) != sample_rate:
                            raise RuntimeError("The local voice model changed sample rate during narration.")
                        raw.write(samples)
                        raw_frames += samples.size
                    if is_formula:
                        pause_positions.append(raw_frames)
            finally:
                if raw is not None:
                    raw.close()
            if not raw_frames or not sample_rate:
                raise RuntimeError("The prompt-designed voice model returned no narration audio.")
            tempo = audio_tempo_for_pace(raw_frames, sample_rate, word_count, settings["pace_wpm"])
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw_wave),
                 "-af", f"atempo={tempo:.5f}", "-ac", "1", "-ar", str(sample_rate),
                 "-c:a", "pcm_s16le", str(paced_wave)], timeout=300)
            with sf.SoundFile(str(paced_wave), "r") as source, \
                    sf.SoundFile(str(wave), "w", samplerate=sample_rate, channels=1, subtype="PCM_16") as output:
                paced_frames = source.frames
                current_frame = 0
                for raw_position in pause_positions:
                    boundary = round(raw_position * paced_frames / raw_frames)
                    boundary = max(current_frame, min(paced_frames, boundary))
                    if boundary > current_frame:
                        source.seek(current_frame)
                        output.write(source.read(boundary - current_frame, dtype="float32"))
                    output.write(np.zeros(FORMULA_PAUSE_SECONDS * sample_rate, dtype=np.float32))
                    current_frame = boundary
                if current_frame < paced_frames:
                    source.seek(current_frame)
                    while True:
                        samples = source.read(65536, dtype="float32")
                        if not len(samples):
                            break
                        output.write(samples)
    return f"Qwen3-TTS designed voice — {settings['voice_design_name']}"

def voice_worker_token():
    token_file = ROOT / "models" / "voice-worker.token"
    token_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        with token_file.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(32))
    except FileExistsError:
        pass
    token = token_file.read_text(encoding="ascii").strip()
    if not token:
        raise RuntimeError("The local voice-worker token is empty. Restart EduStudio to recreate it.")
    return token

def _voice_worker_urlopen(path, token, payload=None, timeout=3):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(f"http://{VOICE_WORKER_HOST}:{VOICE_WORKER_PORT}{path}", data=data,
                      headers={"X-EduStudio-Token": token, "Content-Type": "application/json"},
                      method="POST" if data is not None else "GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        try:
            message = json.loads(exc.read().decode("utf-8")).get("error", "")
        except (ValueError, AttributeError):
            message = ""
        if exc.code == 403:
            raise RuntimeError("The local voice-worker port is occupied by another process; no other process was changed.") from exc
        raise RuntimeError(message or f"The local voice worker returned HTTP {exc.code}.") from exc
    except URLError as exc:
        raise ConnectionError("The local voice worker is not responding.") from exc

def voice_worker_status():
    token_file = ROOT / "models" / "voice-worker.token"
    if not token_file.is_file():
        return {"voice_worker_running": False, "xtts_voice_loaded": False, "kokoro_voice_loaded": False,
                "qwen_voice_model_loaded": False, "prompt_voice_supported": False}
    try:
        status = _voice_worker_urlopen("/health", token_file.read_text(encoding="ascii").strip(), timeout=0.5)
    except (OSError, RuntimeError, ConnectionError, ValueError):
        return {"voice_worker_running": False, "xtts_voice_loaded": False, "kokoro_voice_loaded": False,
                "qwen_voice_model_loaded": False, "prompt_voice_supported": False}
    if status.get("worker") != VOICE_WORKER_ID:
        return {"voice_worker_running": False, "xtts_voice_loaded": False, "kokoro_voice_loaded": False,
                "qwen_voice_model_loaded": False, "prompt_voice_supported": False}
    return {"voice_worker_running": True,
            "xtts_voice_loaded": bool(status.get("xtts_voice_loaded")),
            "kokoro_voice_loaded": bool(status.get("kokoro_voice_loaded")),
            "qwen_voice_model_loaded": bool(status.get("qwen_voice_model_loaded")),
            "prompt_voice_supported": bool(status.get("prompt_voice_supported")),
            "voice_worker_stage": str(status.get("stage", "Ready"))[:160]}

def ensure_voice_worker():
    ensure_dirs()
    token = voice_worker_token()
    try:
        status = _voice_worker_urlopen("/health", token)
    except ConnectionError:
        status = None
    if status:
        if status.get("worker") != VOICE_WORKER_ID:
            raise RuntimeError("The local voice-worker port is occupied by another process; no other process was changed.")
        return token

    environment = os.environ.copy()
    environment["EDUSTUDIO_VOICE_WORKER_TOKEN"] = token
    environment["EDUSTUDIO_VOICE_WORKER_PORT"] = str(VOICE_WORKER_PORT)
    log_path = ROOT / "models" / "voice-worker.log"
    creation_flags = subprocess.DETACHED_PROCESS if os.name == "nt" else 0
    try:
        with log_path.open("ab") as log:
            process = subprocess.Popen([sys.executable, "-u", str(ROOT / "voice_model_worker.py")],
                cwd=ROOT, env=environment, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, close_fds=True, creationflags=creation_flags)
    except OSError as exc:
        raise RuntimeError(f"Could not start the persistent local voice worker: {exc}") from exc

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        try:
            status = _voice_worker_urlopen("/health", token)
            if status.get("worker") == VOICE_WORKER_ID:
                return token
            raise RuntimeError("The local voice-worker port is occupied by another process; no other process was changed.")
        except ConnectionError:
            if process.poll() is not None:
                break
            time.sleep(0.2)
    raise RuntimeError(f"The persistent local voice worker did not start. Check {log_path} for details.")

def voice_worker_synthesize(text, wave, voice_settings):
    token = ensure_voice_worker()
    result = _voice_worker_urlopen("/synthesize", token,
        {"text": str(text), "wave": str(Path(wave).resolve()), "voice_settings": voice_settings},
        timeout=VOICE_WORKER_TIMEOUT)
    return str(result.get("voice", "Local neural voice"))

def voice_worker_create_prompt_voice(prompt, target):
    token = ensure_voice_worker()
    status = _voice_worker_urlopen("/health", token)
    if not status.get("prompt_voice_supported"):
        return create_prompt_voice_local(prompt, target)
    return _voice_worker_urlopen("/design", token,
        {"prompt": prompt, "wave": str(Path(target).resolve())}, timeout=VOICE_WORKER_TIMEOUT)

@lru_cache(maxsize=1)
def xtts_pipeline():
    os.environ.setdefault("TTS_HOME", str(ROOT / "models" / "coqui"))
    os.environ["COQUI_TOS_AGREED"] = "1"
    try:
        import torch
        from TTS.api import TTS
    except ImportError as exc:
        raise RuntimeError("The local XTTS voice-cloning runtime is missing. Close EduStudio and reopen start-edustudio.bat to install it.") from exc
    device = "cuda" if torch.cuda.is_available() else "cpu"
    return TTS("tts_models/multilingual/multi-dataset/xtts_v2", progress_bar=False).to(device)

def render_xtts_voice(text, wave, voice_settings):
    import numpy as np
    import soundfile as sf

    settings = clean_voice_settings(voice_settings)
    if settings["voice_engine"] != "xtts":
        raise RuntimeError("Upload and save an authorized voice sample before using voice cloning.")
    reference = ROOT / settings["speaker_path"]
    with VOICE_LOCK:
        if STATE["rendering"] and not xtts_pipeline.cache_info().currsize:
            STATE["stage"] = "Loading local XTTS model; first use downloads its weights"
        model = xtts_pipeline()
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            raise RuntimeError("FFmpeg is required to pace the uploaded voice recording.")
        wave.parent.mkdir(parents=True, exist_ok=True)
        pause_positions = []
        word_count = 0
        raw_frames = 0
        with tempfile.TemporaryDirectory(prefix="xtts-pace-", dir=wave.parent) as temp_dir:
            raw_wave = Path(temp_dir) / "speech.wav"
            paced_wave = Path(temp_dir) / "paced-speech.wav"
            with sf.SoundFile(str(raw_wave), "w", samplerate=KOKORO_SAMPLE_RATE, channels=1, subtype="PCM_16") as raw:
                for segment, is_formula in narration_segments(text):
                    if is_formula:
                        pause_positions.append(raw_frames)
                    word_count += len(segment.split())
                    for chunk in split_tts_text(segment):
                        samples = model.tts(text=chunk, speaker_wav=str(reference), language="en")
                        if hasattr(samples, "detach"):
                            samples = samples.detach().cpu().numpy()
                        samples = smooth_audio_chunk(samples, KOKORO_SAMPLE_RATE)
                        if samples.size:
                            raw.write(samples)
                            raw_frames += samples.size
                    if is_formula:
                        pause_positions.append(raw_frames)
            if not raw_frames:
                raise RuntimeError("The uploaded voice model returned no audio. Try a different sample or shorter narration.")
            tempo = audio_tempo_for_pace(raw_frames, KOKORO_SAMPLE_RATE, word_count, settings["pace_wpm"])
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw_wave),
                 "-af", f"atempo={tempo:.5f}", "-ac", "1", "-ar", str(KOKORO_SAMPLE_RATE),
                 "-c:a", "pcm_s16le", str(paced_wave)], timeout=300)
            with sf.SoundFile(str(paced_wave), "r") as source, \
                    sf.SoundFile(str(wave), "w", samplerate=KOKORO_SAMPLE_RATE, channels=1, subtype="PCM_16") as output:
                paced_frames = source.frames
                current_frame = 0
                for raw_position in pause_positions:
                    boundary = round(raw_position * paced_frames / raw_frames) if raw_frames else 0
                    boundary = max(current_frame, min(paced_frames, boundary))
                    if boundary > current_frame:
                        source.seek(current_frame)
                        output.write(source.read(boundary - current_frame, dtype="float32"))
                    output.write(np.zeros(FORMULA_PAUSE_SECONDS * KOKORO_SAMPLE_RATE, dtype=np.float32))
                    current_frame = boundary
                if current_frame < paced_frames:
                    source.seek(current_frame)
                    while True:
                        samples = source.read(65536, dtype="float32")
                        if not len(samples):
                            break
                        output.write(samples)
    return "XTTS-v2 cloned voice"

def render_voice(text, wave, voice_settings):
    settings = clean_voice_settings(voice_settings)
    if settings["voice_engine"] == "qwen":
        token = ensure_voice_worker()
        status = _voice_worker_urlopen("/health", token)
        if not status.get("prompt_voice_supported"):
            return render_voice_local(text, wave, settings)
    return voice_worker_synthesize(text, wave, settings)

def render_voice_local(text, wave, voice_settings):
    settings = clean_voice_settings(voice_settings)
    if settings["voice_engine"] == "xtts":
        return render_xtts_voice(text, wave, settings)
    if settings["voice_engine"] == "qwen":
        return render_qwen_voice(text, wave, settings)
    return render_kokoro_voice(text, wave, settings)

def generate_ambient_music(target):
    import numpy as np
    import soundfile as sf

    sample_rate, duration, fade = 44100, 60, 2.0
    time = np.arange(sample_rate * duration, dtype=np.float32) / sample_rate
    chords = ((130.81, 164.81, 196.00, 246.94), (110.00, 130.81, 164.81, 196.00),
              (87.31, 110.00, 130.81, 164.81), (98.00, 123.47, 146.83, 196.00))
    chord_audio = []
    vibrato = 0.025 * np.sin(2 * np.pi * 0.08 * time)
    for chord in chords:
        pad = np.zeros_like(time)
        for frequency in chord:
            phase = 2 * np.pi * frequency * time + vibrato
            pad += np.sin(phase) + 0.16 * np.sin(2 * phase) + 0.04 * np.sin(3 * phase)
        chord_audio.append((pad / len(chord) * 0.18).astype(np.float32))
    phase = np.mod(time + fade / 2, duration)
    chord_index = (phase // 15).astype(np.int8)
    local_time = phase % 15
    music = np.empty_like(time)
    for index, current in enumerate(chord_audio):
        mask = chord_index == index
        local = local_time[mask]
        values = current[mask].copy()
        blend_in = local < fade
        if np.any(blend_in):
            weight = 0.5 - 0.5 * np.cos(np.pi * local[blend_in] / fade)
            previous = chord_audio[(index - 1) % len(chord_audio)][mask][blend_in]
            values[blend_in] = previous * (1 - weight) + values[blend_in] * weight
        blend_out = local >= 15 - fade
        if np.any(blend_out):
            weight = 0.5 - 0.5 * np.cos(np.pi * (local[blend_out] - (15 - fade)) / fade)
            following = chord_audio[(index + 1) % len(chord_audio)][mask][blend_out]
            values[blend_out] = values[blend_out] * (1 - weight) + following * weight
        music[mask] = values
    stereo = np.column_stack((music, music * 0.97))
    sf.write(str(target), stereo, sample_rate, subtype="PCM_16")

def audio_mix_filter(duration, music_volume):
    length = f"{duration:.3f}"
    return (f"[1:a]aresample=44100,asetpts=PTS-STARTPTS,asplit=2[voice][sidechain];"
            f"[2:a]aresample=44100,volume={music_volume:.3f},atrim=duration={length},asetpts=PTS-STARTPTS[bed];"
            "[bed][sidechain]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=500[ducked];"
            f"[voice][ducked]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
            f"alimiter=limit=0.95,atrim=duration={length},asetpts=PTS-STARTPTS[outa]")

def resolve_ambient_track(settings):
    settings = clean_voice_settings(settings)
    if not settings["ambient_enabled"]:
        return None
    if settings["ambient_path"]:
        return ROOT / settings["ambient_path"]
    track = MEDIA / "segments" / "ambient-bed.wav"
    if not track.is_file():
        generate_ambient_music(track)
    return track

def render_voice_preview(voice_settings):
    preview = MEDIA / "voice-preview.wav"
    sample = ("Welcome to a new journey through science. Sodium chloride is NaCl. "
              "A useful relation is pA equals xA times pA0.")
    render_voice(sample, preview, voice_settings)
    return preview

def render_video(transitions=True, transition_style=DEFAULT_TRANSITION_STYLE):
    transition_style = clean_transition_style(transition_style)
    if not RENDER_LOCK.acquire(blocking=False):
        raise RuntimeError("A video is already rendering.")
    STATE.update(rendering=True, stage="Preparing local scenes", error="")
    try:
        ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
        if not ffmpeg or not ffprobe:
            raise RuntimeError("Install FFmpeg locally, then reopen this page. No cloud renderer is used.")
        if not importlib.util.find_spec("soundfile"):
            raise RuntimeError("The local audio runtime is missing. Close EduStudio and reopen start-edustudio.bat to install it.")
        project = load_project()
        scenes = project.get("scenes", [])
        if not scenes:
            raise RuntimeError("Import a script and add at least one scene first.")
        voice_settings = clean_voice_settings(project.get("voice_settings"))
        if voice_settings["voice_engine"] == "xtts":
            if not all(importlib.util.find_spec(module) for module in ("TTS", "torch", "torchaudio", "torchcodec")):
                raise RuntimeError("The local XTTS voice-cloning runtime is missing. Close EduStudio and reopen start-edustudio.bat to install it.")
            voice_mode = f"XTTS-v2 cloned voice — {voice_settings['speaker_name']}"
        elif voice_settings["voice_engine"] == "qwen":
            if not importlib.util.find_spec("qwen_tts"):
                raise RuntimeError("The local prompt-voice runtime is missing. Close EduStudio and reopen start-edustudio.bat to install it.")
            voice_mode = f"Qwen3-TTS designed voice — {voice_settings['voice_design_name']}"
        else:
            if not importlib.util.find_spec("kokoro"):
                raise RuntimeError("The local Kokoro voice engine is missing. Close EduStudio and reopen start-edustudio.bat to install it.")
            voice_mode = f"Kokoro neural voice — {VOICE_CHOICES[voice_settings['voice']]['label']}"
        segments_dir = MEDIA / "segments"
        segments_dir.mkdir(parents=True, exist_ok=True)
        concat_file = segments_dir / "concat.txt"
        audio_concat_file = segments_dir / "audio-concat.txt"
        listed = []
        total = len(scenes)
        scene_images = []
        for idx, scene in enumerate(scenes, 1):
            image_rel = str(scene.get("image_path", ""))
            image = (ROOT / image_rel).resolve() if image_rel else None
            if not image or not image.is_file() or not image.is_relative_to(MEDIA.resolve()):
                raise RuntimeError(f"Scene {idx} needs its saved collage. Use “Build collage” on that scene, then render again.")
            scene_images.append(image)
        if voice_settings["ambient_enabled"]:
            STATE["stage"] = "Preparing subtle ambient background music"
        music_track = resolve_ambient_track(voice_settings)
        transition_silence = None
        if transitions and total > 1:
            transition_silence = segments_dir / "transition-silence.wav"
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                 "-i", f"anullsrc=channel_layout=mono:sample_rate={KOKORO_SAMPLE_RATE}",
                 "-t", f"{TRANSITION_SECONDS:.3f}", "-c:a", "pcm_s16le", str(transition_silence)], timeout=60)
        for idx, scene in enumerate(scenes, 1):
            STATE["stage"] = f"Generating neural narration for scene {idx} of {total}"
            text = speech_cleanup(scene_narration_text(scene)) or str(scene.get("title", "Scene"))
            text_file = segments_dir / f"narration-{idx:02d}.txt"
            wave = segments_dir / f"voice-{idx:02d}.wav"
            text_file.write_text(text, encoding="utf-8")
            render_voice(text, wave, voice_settings)
            duration = probe_duration(ffprobe, wave)
            image = scene_images[idx - 1]
            segment = segments_dir / f"scene-{idx:02d}.mp4"
            vf = "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2:color=0x070d24,setsar=1,zoompan=z='min(zoom+0.00055,1.10)':d=1:s=1280x720:fps=24,format=yuv420p"
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-loop", "1", "-framerate", "24", "-i", str(image), "-vf", vf, "-an", "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(segment)], timeout=900)
            listed.append(f"file '{segment.name}'")
            if transitions and idx < total:
                STATE["stage"] = f"Generating in-between frames: scene {idx} to {idx + 1}"
                transition = segments_dir / f"transition-{idx:02d}.mp4"
                render_transition(ffmpeg, image, scene_images[idx], transition, style=transition_style)
                listed.append(f"file '{transition.name}'")
        concat_file.write_text("\n".join(listed) + "\n", encoding="utf-8")
        STATE["stage"] = "Joining the finished scenes"
        output = MEDIA / "lesson-video.mp4"
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", concat_file.name, "-an", "-c:v", "libx264", "-preset", "ultrafast", "-movflags", "+faststart", str(output)], cwd=segments_dir, timeout=900)
        voice_files = [f"voice-{idx:02d}.wav" for idx in range(1, total + 1)]
        silence_file = transition_silence.name if transition_silence else None
        audio_entries = audio_timeline_entries(voice_files, silence_file)
        audio_concat_file.write_text("\n".join(f"file '{entry}'" for entry in audio_entries) + "\n", encoding="utf-8")
        audio_track = segments_dir / "narration-timeline.wav"
        run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", audio_concat_file.name, "-c:a", "pcm_s16le", str(audio_track)], cwd=segments_dir, timeout=300)
        duration = probe_video_duration(ffprobe, output)
        finalized = MEDIA / "lesson-video-finalized.mp4"
        if music_track:
            STATE["stage"] = "Mixing ducked ambient music under narration"
            graph = audio_mix_filter(duration, voice_settings["music_volume"])
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(output), "-i", str(audio_track),
                 "-stream_loop", "-1", "-i", str(music_track), "-filter_complex", graph,
                 "-map", "0:v:0", "-map", "[outa]", "-c:v", "copy", "-c:a", "aac", "-b:a", "128k",
                 "-t", f"{duration:.3f}", "-movflags", "+faststart", str(finalized)], timeout=300)
        else:
            audio_filter = f"aresample=44100,apad,atrim=duration={duration:.3f},asetpts=PTS-STARTPTS"
            run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(output), "-i", str(audio_track),
                 "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", audio_filter,
                 "-c:a", "aac", "-b:a", "128k", "-t", f"{duration:.3f}",
                 "-movflags", "+faststart", str(finalized)], timeout=300)
        finalized.replace(output)
        duration = probe_video_duration(ffprobe, output)
        STATE["stage"] = "Video ready"
        return {"renderer_version": RENDERER_VERSION, "video": "/media/studio/lesson-video.mp4", "duration": round(duration), "bytes": output.stat().st_size,
                "resolution": "1280x720", "scenes": total,
                "transitions": max(0, total - 1) if transitions else 0,
                "transition_frames": (max(0, total - 1) * round(TRANSITION_SECONDS * TRANSITION_FPS)) if transitions else 0,
                "transition_style": transition_style if transitions else None,
                "voice": voice_mode,
                "background_music": bool(music_track),
                "credits_used": 0}
    finally:
        STATE["rendering"] = False
        RENDER_LOCK.release()

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print("Scene Studio | " + fmt % args)
    def send_json(self, status, data):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def body(self):
        size = int(self.headers.get("Content-Length", "0"))
        if size > MAX_BODY: raise ValueError("Upload is too large for this local editor.")
        return json.loads(self.rfile.read(size) or b"{}")
    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/api/update/check":
            try:
                return self.send_json(200, update_manager.check_for_updates(ROOT))
            except update_manager.UpdateError as exc:
                return self.send_json(503, {"error": str(exc)[:900]})
        if path == "/api/status":
            ffmpeg = shutil.which("ffmpeg")
            voice_engine = bool(importlib.util.find_spec("kokoro") and importlib.util.find_spec("soundfile"))
            prompt_voice_engine = bool(importlib.util.find_spec("qwen_tts") and importlib.util.find_spec("torch"))
            model_cache = ROOT / "models" / "huggingface" / "hub" / "models--hexgrad--Kokoro-82M" / "snapshots"
            worker = voice_worker_status()
            state = dict(STATE)
            if str(worker.get("voice_worker_stage", "")).startswith(("Loading local ", "Synthesizing with the loaded local ")):
                state["stage"] = worker["voice_worker_stage"]
            return self.send_json(200, {"ffmpeg": bool(ffmpeg), "ffprobe": bool(shutil.which("ffprobe")),
                "neural_voice_available": voice_engine,
                "prompt_voice_available": prompt_voice_engine,
                "xtts_voice_available": all(importlib.util.find_spec(module) for module in ("TTS", "torch", "torchaudio", "torchcodec")),
                "neural_voice_cached": model_cache.is_dir() and any(model_cache.iterdir()),
                "renderer_version": RENDERER_VERSION, **state, **worker})
        if path == "/api/project": return self.send_json(200, load_project())
        if path.startswith("/media/"):
            target = (ROOT / unquote(path.lstrip("/"))).resolve()
            if not target.is_relative_to(MEDIA.resolve()) or not target.is_file(): return self.send_json(404, {"error": "Media file not found."})
            size = target.stat().st_size; range_header = self.headers.get("Range", "")
            start, end, status = 0, size - 1, 200
            m = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if m:
                start = int(m.group(1) or 0); end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1); status = 206
            if start > end or start >= size: self.send_response(416); self.end_headers(); return
            length = end - start + 1
            self.send_response(status); self.send_header("Content-Type", mimetypes.guess_type(target.name)[0] or "application/octet-stream")
            self.send_header("Accept-Ranges", "bytes"); self.send_header("Content-Length", str(length))
            if status == 206: self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
            with target.open("rb") as stream:
                stream.seek(start); self.wfile.write(stream.read(length))
            return
        target = STATIC / ("index.html" if path == "/" else path.lstrip("/"))
        if not target.resolve().is_relative_to(STATIC.resolve()) or not target.is_file(): return self.send_json(404, {"error": "Not found."})
        raw = target.read_bytes(); self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_POST(self):
        try:
            path = urlparse(self.path).path
            data = self.body()
            if path == "/api/update/apply":
                if RENDER_LOCK.locked() or VOICE_LOCK.locked():
                    return self.send_json(409, {"error": "Wait until rendering and voice generation finish before updating."})
                if not UPDATE_LOCK.acquire(blocking=False):
                    return self.send_json(409, {"error": "An EduStudio update is already running."})
                try:
                    try:
                        return self.send_json(200, update_manager.apply_updates(ROOT))
                    except update_manager.UpdateError as exc:
                        return self.send_json(409, {"error": str(exc)[:900]})
                finally:
                    UPDATE_LOCK.release()
            if path == "/api/import":
                script = str(data.get("script", ""))
                if not script.strip(): return self.send_json(400, {"error": "Choose a script file first."})
                project = import_project(script, data.get("title", "Untitled lesson"), data.get("previous_scenes", []))
                return self.send_json(200, {"project": project, "scene_count": len(project["scenes"])})
            if path == "/api/project": return self.send_json(200, {"project": save_project(data.get("project", {}))})
            if path == "/api/reset": return self.send_json(200, {"project": reset_project()})
            if path == "/api/voice-design":
                if RENDER_LOCK.locked() or VOICE_LOCK.locked():
                    return self.send_json(409, {"error": "Wait until rendering and voice generation finish before designing another voice."})
                prompt = validate_voice_design_prompt(data.get("prompt", ""))
                name = re.sub(r"[\r\n\x00-\x1f]", " ", str(data.get("name", "My prompt narrator"))).strip()[:100]
                target = MEDIA / "voices" / f"prompt-{secrets.token_hex(8)}.wav"
                created = voice_worker_create_prompt_voice(prompt, target)
                return self.send_json(200, {**created, "voice_design_name": name or "My prompt narrator",
                                            "voice_design_prompt": prompt})
            if path == "/api/voice-preview":
                raw_settings = data.get("voice_settings")
                raw_settings = raw_settings if isinstance(raw_settings, dict) else {}
                settings = clean_voice_settings(raw_settings)
                if raw_settings.get("voice_engine") == "xtts" and settings["voice_engine"] != "xtts":
                    return self.send_json(400, {"error": "Upload and save an authorized voice sample before previewing it."})
                if raw_settings.get("voice_engine") == "qwen" and settings["voice_engine"] != "qwen":
                    return self.send_json(400, {"error": "Create a prompt-designed voice before previewing it."})
                preview = render_voice_preview(settings)
                if settings["voice_engine"] == "xtts":
                    label = f"XTTS-v2 cloned voice — {settings['speaker_name']}"
                elif settings["voice_engine"] == "qwen":
                    label = f"Qwen3-TTS designed voice — {settings['voice_design_name']}"
                else:
                    label = VOICE_CHOICES[settings["voice"]]["label"]
                return self.send_json(200, {"preview": "/media/studio/voice-preview.wav",
                                            "voice": label})
            if path == "/api/voice-reference":
                if not data.get("voice_permission_confirmed"):
                    return self.send_json(400, {"error": "Confirm that you own or have permission to use this voice recording."})
                if not data.get("xtts_license_accepted"):
                    return self.send_json(400, {"error": "Accept the XTTS-v2 non-commercial model license before uploading a voice sample."})
                uploaded_voice = store_voice_reference(str(data.get("data", "")), str(data.get("filename", "")))
                return self.send_json(200, uploaded_voice)
            if path == "/api/voice-reference-clear":
                (ROOT / VOICE_REFERENCE_PATH).unlink(missing_ok=True)
                return self.send_json(200, {"speaker_path": "", "speaker_name": ""})
            if path == "/api/ambient-track":
                data_url = str(data.get("data", ""))
                match = re.fullmatch(r"data:audio/([a-z0-9.+-]+);base64,([A-Za-z0-9+/=]+)", data_url, re.I)
                if not match or match.group(1).lower() not in MUSIC_FORMATS:
                    return self.send_json(400, {"error": "Choose an MP3, WAV, M4A, AAC, OGG, WEBM, or FLAC audio track."})
                payload = base64.b64decode(match.group(2), validate=True)
                if len(payload) > MAX_AUDIO_UPLOAD:
                    return self.send_json(413, {"error": "Background music must be under 20 MB."})
                target = MEDIA / f"ambient-track.{MUSIC_FORMATS[match.group(1).lower()]}"
                target.write_bytes(payload)
                return self.send_json(200, {"ambient_path": target.relative_to(ROOT).as_posix()})
            if path == "/api/scene-image":
                sid = re.sub(r"[^a-zA-Z0-9_-]", "", str(data.get("scene_id", "")))[:48]
                image = str(data.get("image", ""))
                match = re.match(r"data:image/(jpeg|png|webp);base64,([A-Za-z0-9+/=]+)$", image)
                if not sid or not match: return self.send_json(400, {"error": "Choose image files to build a collage."})
                payload = base64.b64decode(match.group(2), validate=True)
                if len(payload) > 12 * 1024 * 1024: return self.send_json(413, {"error": "Collage must be under 12 MB."})
                ext = "jpg" if match.group(1) == "jpeg" else match.group(1)
                folder = MEDIA / "images"; folder.mkdir(parents=True, exist_ok=True)
                target = folder / f"{sid}.{ext}"; target.write_bytes(payload)
                return self.send_json(200, {"image_path": target.relative_to(ROOT).as_posix(), "url": "/" + target.relative_to(ROOT).as_posix()})
            if path == "/api/render":
                result = render_video(bool(data.get("transitions", True)), data.get("transition_style"))
                return self.send_json(200, result)
            return self.send_json(404, {"error": "Unknown action."})
        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": str(exc)[:700]})
        except subprocess.TimeoutExpired:
            STATE.update(stage="Render stopped", error="A local media step timed out. Try fewer scenes or shorter narration.")
            return self.send_json(504, {"error": STATE["error"]})
        except Exception as exc:
            STATE.update(stage="Render stopped", error=str(exc)[:900])
            return self.send_json(500, {"error": str(exc)[:900]})

if __name__ == "__main__":
    ensure_dirs()
    print(f"EduStudio Scene Studio running at http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
