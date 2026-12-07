import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class PromptVoiceTests(unittest.TestCase):
    def test_voice_design_prompt_is_required_and_bounded(self):
        with self.assertRaisesRegex(ValueError, "Describe the voice"):
            app.validate_voice_design_prompt("   ")
        with self.assertRaisesRegex(ValueError, "600 characters"):
            app.validate_voice_design_prompt("a" * 601)

        self.assertEqual(app.validate_voice_design_prompt("  Warm science narrator.  "),
                         "Warm science narrator.")

    def test_prompt_voice_settings_need_a_saved_local_reference(self):
        voice_path = "media/studio/voices/prompt-0123456789abcdef.wav"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            reference = root / voice_path
            reference.parent.mkdir(parents=True)
            reference.write_bytes(b"designed voice sample")
            settings = {**app.default_voice_settings(), "voice_engine": "qwen",
                        "voice_design_path": voice_path,
                        "voice_design_prompt": "A warm, clear Indian-English science narrator.",
                        "voice_design_name": "My narrator"}

            with patch.object(app, "ROOT", root):
                cleaned = app.clean_voice_settings(settings)
                outside = app.clean_voice_settings({**settings, "voice_design_path": "../../private.wav"})

        self.assertEqual(cleaned["voice_engine"], "qwen")
        self.assertEqual(cleaned["voice_design_path"], voice_path)
        self.assertEqual(cleaned["voice_design_name"], "My narrator")
        self.assertEqual(outside["voice_engine"], "kokoro")
        self.assertEqual(outside["voice_design_path"], "")

    def test_prompt_voice_synthesis_uses_qwen_engine(self):
        voice_path = "media/studio/voices/prompt-0123456789abcdef.wav"
        settings = {**app.default_voice_settings(), "voice_engine": "qwen",
                    "voice_design_path": voice_path,
                    "voice_design_prompt": "Warm presenter"}

        with patch.object(app, "clean_voice_settings", return_value=settings), \
                patch.object(app, "render_qwen_voice", return_value="Prompt voice") as render:
            result = app.render_voice_local("A sample line.", Path("voice.wav"), settings)

        self.assertEqual(result, "Prompt voice")
        render.assert_called_once_with("A sample line.", Path("voice.wav"), settings)

    def test_create_prompt_voice_writes_generated_sample_under_voice_storage(self):
        import numpy as np

        class FakeModel:
            def generate_voice_design(self, **kwargs):
                self.kwargs = kwargs
                return [np.ones(2400, dtype=np.float32)], 24000

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            media = root / "media" / "studio"
            target = media / "voices" / "prompt-0123456789abcdef.wav"
            model = FakeModel()
            with patch.object(app, "ROOT", root), patch.object(app, "MEDIA", media), \
                    patch.object(app, "qwen_pipeline", return_value=model):
                result = app.create_prompt_voice_local("A warm, clear presenter.", target)

            self.assertTrue(target.is_file())
            self.assertEqual(result["voice_design_path"], "media/studio/voices/prompt-0123456789abcdef.wav")
            self.assertEqual(model.kwargs["instruct"], "A warm, clear presenter.")

    def test_create_prompt_voice_rejects_paths_outside_voice_storage(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            media = root / "media" / "studio"
            with patch.object(app, "ROOT", root), patch.object(app, "MEDIA", media):
                with self.assertRaisesRegex(ValueError, "inside local voice storage"):
                    app.create_prompt_voice_local("Warm narrator", root / "outside.wav")

    def test_prompt_voice_narration_preserves_formula_pauses(self):
        import numpy as np
        import shutil
        import soundfile as sf

        class FakeModel:
            def create_voice_clone_prompt(self, **kwargs):
                self.reference = kwargs
                return "cached-speaker-prompt"

            def generate_voice_clone(self, **kwargs):
                self.chunks = getattr(self, "chunks", []) + [kwargs["text"]]
                return [np.ones(4800, dtype=np.float32)], 24000

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            media = root / "media" / "studio"
            reference = media / "voices" / "prompt-0123456789abcdef.wav"
            output = media / "segments" / "voice.wav"
            reference.parent.mkdir(parents=True)
            reference.write_bytes(b"prompt voice reference")
            model = FakeModel()
            settings = {**app.default_voice_settings(), "voice_engine": "qwen",
                        "voice_design_path": reference.relative_to(root).as_posix(),
                        "voice_design_prompt": "Warm science narrator"}

            def fake_ffmpeg(command, timeout=300):
                shutil.copyfile(command[command.index("-i") + 1], command[-1])

            with patch.object(app, "ROOT", root), patch.object(app, "MEDIA", media), \
                    patch.object(app, "qwen_pipeline", return_value=model), \
                    patch.object(app.shutil, "which", return_value="ffmpeg"), \
                    patch.object(app, "run", side_effect=fake_ffmpeg):
                voice = app.render_qwen_voice("The formula is p_A = x_A times p_A^0.", output, settings)

            self.assertTrue(output.is_file())
            self.assertGreaterEqual(sf.info(str(output)).duration, 2.0)
            self.assertEqual(voice, "Qwen3-TTS designed voice — My prompt narrator")
            self.assertEqual(model.reference["ref_text"], app.VOICE_DESIGN_REFERENCE_TEXT)


class PromptVoiceApiTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def post(self, payload):
        request = Request(f"http://127.0.0.1:{self.server.server_port}/api/voice-design",
                          data=json.dumps(payload).encode("utf-8"),
                          headers={"Content-Type": "application/json"}, method="POST")
        return urlopen(request, timeout=3)

    def test_api_validates_prompt_before_starting_model(self):
        with patch.object(app, "voice_worker_create_prompt_voice") as create:
            with self.assertRaises(HTTPError) as error:
                self.post({"prompt": "  "})

        self.assertEqual(error.exception.code, 400)
        create.assert_not_called()

    def test_api_returns_local_prompt_voice_profile(self):
        expected = {"voice_design_path": "media/studio/voices/prompt-0123456789abcdef.wav",
                    "voice": "Qwen3-TTS prompt-designed voice"}
        with patch.object(app, "voice_worker_create_prompt_voice", return_value=expected) as create:
            with self.post({"prompt": "Warm presenter", "name": "Science narrator"}) as response:
                result = json.loads(response.read().decode("utf-8"))

        self.assertEqual(result["voice_design_path"], expected["voice_design_path"])
        self.assertEqual(result["voice_design_name"], "Science narrator")
        self.assertEqual(result["voice_design_prompt"], "Warm presenter")
        create.assert_called_once()


if __name__ == "__main__":
    unittest.main()