import base64
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app


class CustomVoiceTests(unittest.TestCase):
    def test_voice_sample_data_url_is_decoded_and_mime_checked(self):
        encoded = base64.b64encode(b"audio sample").decode("ascii")

        self.assertEqual(app.decode_voice_reference(f"data:audio/wav;base64,{encoded}"),
                         ("wav", b"audio sample"))
        with self.assertRaisesRegex(ValueError, "Choose an MP3"):
            app.decode_voice_reference(f"data:application/octet-stream;base64,{encoded}")

    def test_voice_sample_upload_size_and_duration_are_bounded(self):
        with self.assertRaisesRegex(ValueError, "under 20 MB"):
            app.decode_voice_reference("data:audio/wav;base64," + "A" * (app.MAX_AUDIO_UPLOAD * 2))
        app.validate_voice_reference_duration(5)
        app.validate_voice_reference_duration(30)
        with self.assertRaisesRegex(ValueError, "between 5 and 30 seconds"):
            app.validate_voice_reference_duration(4.9)
        with self.assertRaisesRegex(ValueError, "between 5 and 30 seconds"):
            app.validate_voice_reference_duration(30.1)

    def test_voice_sample_is_normalized_and_saved_inside_the_copy(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            media = root / "media" / "studio"
            encoded = base64.b64encode(b"source audio").decode("ascii")

            def fake_run(command, **_kwargs):
                if "-show_entries" in command:
                    return "8.0"
                Path(command[-1]).write_bytes(b"normalized wav")
                return ""

            with patch.object(app, "ROOT", root), patch.object(app, "MEDIA", media), \
                    patch.object(app.shutil, "which", return_value="ffmpeg"), \
                    patch.object(app, "run", side_effect=fake_run):
                saved = app.store_voice_reference(f"data:audio/wav;base64,{encoded}", "sample.wav")

            target = root / app.VOICE_REFERENCE_PATH
            self.assertEqual(saved["speaker_path"], app.VOICE_REFERENCE_PATH)
            self.assertEqual(saved["speaker_name"], "sample.wav")
            self.assertEqual(target.read_bytes(), b"normalized wav")
            self.assertEqual(list((media / "voices").iterdir()), [target])

    def test_saved_custom_voice_remains_default_after_script_import(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data = root / "data"
            project_path = data / "project.json"
            media = root / "media" / "studio"
            reference = root / app.VOICE_REFERENCE_PATH
            data.mkdir()
            reference.parent.mkdir(parents=True)
            reference.write_bytes(b"normalized test voice")
            settings = {**app.default_voice_settings(), "voice_engine": "xtts",
                        "speaker_path": app.VOICE_REFERENCE_PATH, "speaker_name": "my voice.wav",
                        "voice_permission_confirmed": True, "xtts_license_accepted": True}

            with patch.object(app, "ROOT", root), patch.object(app, "DATA", data), \
                    patch.object(app, "PROJECT", project_path), patch.object(app, "MEDIA", media):
                app.save_project({"voice_settings": settings})
                imported = app.import_project("A new narration script.", "New episode")

            self.assertEqual(imported["voice_settings"]["voice_engine"], "xtts")
            self.assertEqual(imported["voice_settings"]["speaker_path"], app.VOICE_REFERENCE_PATH)
            self.assertEqual(imported["voice_settings"]["speaker_name"], "my voice.wav")

    def test_custom_voice_requires_an_existing_authorized_reference(self):
        settings = app.clean_voice_settings({"voice_engine": "xtts",
                                             "speaker_path": "../../private.wav",
                                             "voice_permission_confirmed": True,
                                             "xtts_license_accepted": True})

        self.assertEqual(settings["voice_engine"], "kokoro")
        self.assertEqual(settings["speaker_path"], "")

    def test_xtts_chunks_long_text_without_dropping_words(self):
        text = "This is a first sentence with several words. " * 12
        chunks = app.split_tts_text(text, max_characters=70)

        self.assertGreater(len(chunks), 1)
        self.assertEqual(" ".join(chunks).split(), text.split())
        self.assertTrue(all(len(chunk) <= 70 for chunk in chunks))

    def test_voice_synthesis_uses_persistent_worker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            reference = root / app.VOICE_REFERENCE_PATH
            reference.parent.mkdir(parents=True)
            reference.write_bytes(b"authorized test reference")
            settings = {**app.default_voice_settings(), "voice_engine": "xtts",
                        "speaker_path": app.VOICE_REFERENCE_PATH,
                        "voice_permission_confirmed": True, "xtts_license_accepted": True}
            target = root / "voice.wav"

            with patch.object(app, "ROOT", root), \
                    patch.object(app, "voice_worker_synthesize", return_value="persistent voice", create=True) as worker, \
                    patch.object(app, "render_xtts_voice", return_value="process-local voice"):
                cleaned_settings = app.clean_voice_settings(settings)
                result = app.render_voice("A test sentence.", target, settings)

            self.assertEqual(result, "persistent voice")
            worker.assert_called_once_with("A test sentence.", target, cleaned_settings)

    def test_voice_worker_token_is_stable_across_app_restarts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)

            with patch.object(app, "ROOT", root):
                first_token = app.voice_worker_token()
                second_token = app.voice_worker_token()

            self.assertEqual(first_token, second_token)
            self.assertEqual((root / "models" / "voice-worker.token").read_text(encoding="ascii"), first_token)

    def test_voice_worker_status_does_not_start_a_worker(self):
        with tempfile.TemporaryDirectory() as temp_dir, patch.object(app, "ROOT", Path(temp_dir)):
            status = app.voice_worker_status()

        self.assertFalse(status["voice_worker_running"])
        self.assertFalse(status["xtts_voice_loaded"])
        self.assertFalse(status["kokoro_voice_loaded"])

    def test_xtts_pacing_targets_selected_words_per_minute(self):
        self.assertAlmostEqual(app.audio_tempo_for_pace(24000 * 10, 24000, 30, 180), 1.0)
        self.assertAlmostEqual(app.audio_tempo_for_pace(24000 * 4, 24000, 12, 120), 2 / 3)
        self.assertEqual(app.audio_tempo_for_pace(24000 * 20, 24000, 1, 140), 2.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is not installed")
    def test_xtts_render_paces_speech_and_keeps_formula_pauses(self):
        import numpy as np
        import soundfile as sf

        class FakeModel:
            def tts(self, **_kwargs):
                return np.ones(app.KOKORO_SAMPLE_RATE, dtype=np.float32)

        self.assertTrue(any(is_formula for _, is_formula in app.narration_segments("Water H2O forms.")))
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            reference = root / app.VOICE_REFERENCE_PATH
            reference.parent.mkdir(parents=True)
            reference.write_bytes(b"reference")
            wave = root / "preview.wav"
            settings = {**app.default_voice_settings(), "voice_engine": "xtts",
                        "speaker_path": app.VOICE_REFERENCE_PATH, "speaker_name": "Test voice",
                        "voice_permission_confirmed": True, "xtts_license_accepted": True}

            with patch.object(app, "ROOT", root), patch.object(app, "xtts_pipeline") as pipeline:
                pipeline.cache_info.return_value = SimpleNamespace(currsize=1)
                pipeline.return_value = FakeModel()
                app.render_xtts_voice("Water H2O forms.", wave, settings)

            self.assertAlmostEqual(sf.info(str(wave)).duration, 5 * 60 / 137 + 2, delta=0.25)

    def test_embedded_frontend_javascript_parses(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is not installed")
        html = (Path(app.__file__).parent / "static" / "index.html").read_text(encoding="utf-8")
        scripts = re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
        self.assertTrue(scripts)
        result = subprocess.run([node, "-e", "new Function(require('fs').readFileSync(0, 'utf8'))"],
                                input=scripts[-1], text=True, encoding="utf-8",
                                capture_output=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()