"""Persistent loopback-only process that keeps local narration models in memory."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import hmac
import json
import os
import threading
from urllib.parse import urlparse

import app

HOST = "127.0.0.1"
PORT = int(os.environ.get("EDUSTUDIO_VOICE_WORKER_PORT", "8769"))
TOKEN = os.environ.get("EDUSTUDIO_VOICE_WORKER_TOKEN", "")
MAX_BODY = 512 * 1024
SYNTHESIS_LOCK = threading.Lock()


def model_loaded(pipeline):
    return bool(pipeline.cache_info().currsize)


class WorkerHandler(BaseHTTPRequestHandler):
    def log_message(self, _format, *_args):
        pass

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        supplied = self.headers.get("X-EduStudio-Token", "")
        if not TOKEN or not hmac.compare_digest(supplied, TOKEN):
            self.send_json(403, {"error": "Voice worker authorization failed."})
            return False
        return True

    def do_GET(self):
        if urlparse(self.path).path != "/health":
            return self.send_json(404, {"error": "Not found."})
        if not self.authorized():
            return
        return self.send_json(200, {
            "worker": app.VOICE_WORKER_ID,
            "xtts_voice_loaded": model_loaded(app.xtts_pipeline),
            "kokoro_voice_loaded": model_loaded(app.kokoro_pipeline),
            "qwen_voice_model_loaded": app.qwen_model_loaded(),
            "prompt_voice_supported": True,
            "stage": app.STATE.get("stage", "Ready"),
        })

    def do_POST(self):
        path = urlparse(self.path).path
        if path not in ("/synthesize", "/design"):
            return self.send_json(404, {"error": "Not found."})
        if not self.authorized():
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY:
                return self.send_json(413, {"error": "The voice request is too large."})
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if path == "/design":
                prompt = app.validate_voice_design_prompt(payload.get("prompt", ""))
                target = Path(str(payload.get("wave", ""))).resolve()
                if (not target.is_relative_to((app.MEDIA / "voices").resolve())
                        or not target.name.startswith("prompt-") or target.suffix.lower() != ".wav"):
                    return self.send_json(400, {"error": "Generated voices must stay inside local voice storage."})
                with SYNTHESIS_LOCK:
                    loading = not app.qwen_model_loaded() or app.qwen_model_id() != app.VOICE_DESIGN_MODEL
                    app.STATE.update(rendering=True, error="",
                        stage="Loading local Qwen voice design model; first use downloads its weights" if loading
                        else "Synthesizing with the loaded local Qwen voice design model")
                    try:
                        result = app.create_prompt_voice_local(prompt, target)
                    except Exception as exc:
                        app.STATE.update(rendering=False, stage="Voice model error", error=str(exc)[:900])
                        return self.send_json(500, {"error": str(exc)[:900]})
                    app.STATE.update(rendering=False, stage="Ready", error="")
                return self.send_json(200, result)

            text = str(payload.get("text", ""))
            if not text.strip() or len(text) > 70000:
                return self.send_json(400, {"error": "Narration text must be between 1 and 70000 characters."})
            target = Path(str(payload.get("wave", ""))).resolve()
            if not target.is_relative_to(app.MEDIA.resolve()):
                return self.send_json(400, {"error": "Voice output must stay inside EduStudio media storage."})
            raw_settings = payload.get("voice_settings")
            settings = app.clean_voice_settings(raw_settings)
            if isinstance(raw_settings, dict) and raw_settings.get("voice_engine") == "xtts" \
                    and settings["voice_engine"] != "xtts":
                return self.send_json(400, {"error": "The saved XTTS voice reference is unavailable or not authorized."})
            if isinstance(raw_settings, dict) and raw_settings.get("voice_engine") == "qwen" \
                    and settings["voice_engine"] != "qwen":
                return self.send_json(400, {"error": "Create a prompt-designed voice and save its settings before using it."})

            with SYNTHESIS_LOCK:
                if settings["voice_engine"] == "qwen":
                    loading = not app.qwen_model_loaded() or app.qwen_model_id() != app.VOICE_CLONE_MODEL
                    name = "Qwen voice"
                else:
                    pipeline = app.xtts_pipeline if settings["voice_engine"] == "xtts" else app.kokoro_pipeline
                    loading = not model_loaded(pipeline)
                    name = "XTTS" if settings["voice_engine"] == "xtts" else "Kokoro"
                app.STATE.update(rendering=True, error="",
                    stage=f"Loading local {name} voice model; first use may download its weights" if loading
                    else f"Synthesizing with the loaded local {name} voice")
                try:
                    voice = app.render_voice_local(text, target, settings)
                except Exception as exc:
                    app.STATE.update(rendering=False, stage="Voice model error", error=str(exc)[:900])
                    return self.send_json(500, {"error": str(exc)[:900]})
                app.STATE.update(rendering=False, stage="Ready", error="")
            return self.send_json(200, {"voice": voice})
        except (ValueError, json.JSONDecodeError) as exc:
            return self.send_json(400, {"error": str(exc)[:700]})
        except Exception as exc:
            return self.send_json(500, {"error": str(exc)[:900]})


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("EDUSTUDIO_VOICE_WORKER_TOKEN is required.")
    app.ensure_dirs()
    server = ThreadingHTTPServer((HOST, PORT), WorkerHandler)
    server.daemon_threads = True
    server.serve_forever()