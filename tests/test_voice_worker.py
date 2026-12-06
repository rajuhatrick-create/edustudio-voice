import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import app
import voice_model_worker


class VoiceWorkerTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), voice_model_worker.WorkerHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def test_worker_health_requires_its_private_token(self):
        with patch.object(voice_model_worker, "TOKEN", "local-test-token"):
            with self.assertRaises(HTTPError) as error:
                urlopen(f"{self.url}/health", timeout=3)

            self.assertEqual(error.exception.code, 403)
            request = Request(f"{self.url}/health", headers={"X-EduStudio-Token": "local-test-token"})
            with urlopen(request, timeout=3) as response:
                status = json.loads(response.read().decode("utf-8"))

        self.assertEqual(status["worker"], app.VOICE_WORKER_ID)
        self.assertIn("xtts_voice_loaded", status)
        self.assertIn("kokoro_voice_loaded", status)

    def test_worker_synthesis_writes_only_to_local_media(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            media = root / "media" / "studio"
            target = media / "segments" / "voice.wav"
            media.mkdir(parents=True)
            settings = app.default_voice_settings()

            def fake_synthesis(text, wave, voice_settings):
                self.assertEqual(text, "A local sample.")
                self.assertEqual(voice_settings["voice_engine"], "kokoro")
                Path(wave).parent.mkdir(parents=True, exist_ok=True)
                Path(wave).write_bytes(b"test audio")
                return "Kokoro test voice"

            payload = json.dumps({"text": "A local sample.", "wave": str(target),
                                  "voice_settings": settings}).encode("utf-8")
            request = Request(f"{self.url}/synthesize", data=payload,
                headers={"Content-Type": "application/json", "X-EduStudio-Token": "local-test-token"},
                method="POST")

            with patch.object(voice_model_worker, "TOKEN", "local-test-token"), \
                    patch.object(app, "ROOT", root), patch.object(app, "MEDIA", media), \
                    patch.object(app, "render_voice_local", side_effect=fake_synthesis):
                with urlopen(request, timeout=5) as response:
                    result = json.loads(response.read().decode("utf-8"))

            self.assertEqual(result["voice"], "Kokoro test voice")
            self.assertEqual(target.read_bytes(), b"test audio")


if __name__ == "__main__":
    unittest.main()