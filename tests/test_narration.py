import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app


class NarrationTests(unittest.TestCase):
    def test_reset_starts_blank_project_and_preserves_uploaded_voice_and_models(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            data = root / "data"
            media = root / "media" / "studio"
            images = media / "images"
            segments = media / "segments"
            voices = media / "voices"
            models = root / "models" / "coqui"
            data.mkdir(parents=True)
            images.mkdir(parents=True)
            segments.mkdir(parents=True)
            voices.mkdir(parents=True)
            models.mkdir(parents=True)
            voice_sample = voices / "custom-speaker.wav"
            voice_sample.write_bytes(b"voice")
            (images / "scene.jpg").write_bytes(b"image")
            (segments / "voice.wav").write_bytes(b"audio")
            (media / "lesson-video.mp4").write_bytes(b"video")
            (media / "lesson-video-finalized.mp4").write_bytes(b"video")
            (media / "voice-preview.wav").write_bytes(b"audio")
            (media / "ambient-track.mp3").write_bytes(b"music")
            (models / "model.bin").write_bytes(b"model")
            settings = {**app.default_voice_settings(), "voice_engine": "xtts",
                        "speaker_path": app.VOICE_REFERENCE_PATH, "speaker_name": "Test narrator",
                        "voice_permission_confirmed": True, "xtts_license_accepted": True,
                        "ambient_path": "media/studio/ambient-track.mp3"}

            with patch.multiple(app, ROOT=root, DATA=data, MEDIA=media, PROJECT=data / "project.json"):
                app.save_project({"title": "Old episode", "script": "Old script",
                                  "scenes": [{"id": "scene-1", "title": "Old scene"}],
                                  "voice_settings": settings})

                project = app.reset_project()

                self.assertEqual(project["title"], "Untitled lesson")
                self.assertEqual(project["script"], "")
                self.assertEqual(project["scenes"], [])
                self.assertEqual(project["voice_settings"]["voice_engine"], "xtts")
                self.assertEqual(project["voice_settings"]["speaker_name"], "Test narrator")
                self.assertEqual(project["voice_settings"]["speaker_path"], app.VOICE_REFERENCE_PATH)
                self.assertEqual(project["voice_settings"]["ambient_path"], "")
                self.assertEqual(list(images.iterdir()), [])
                self.assertEqual(list(segments.iterdir()), [])
                self.assertFalse((media / "lesson-video.mp4").exists())
                self.assertFalse((media / "lesson-video-finalized.mp4").exists())
                self.assertFalse((media / "voice-preview.wav").exists())
                self.assertFalse((media / "ambient-track.mp3").exists())
                self.assertTrue(voice_sample.exists())
                self.assertTrue((models / "model.bin").exists())

    def test_reset_is_rejected_while_video_is_rendering(self):
        app.RENDER_LOCK.acquire()
        try:
            with self.assertRaisesRegex(RuntimeError, "render"):
                app.reset_project()
        finally:
            app.RENDER_LOCK.release()

    def test_extra_scene_narration_is_kept_with_primary_narration(self):
        self.assertEqual(app.scene_narration_text({
            "narration": "Explain the cell.",
            "extra_narration": "Point out the salt bridge.",
        }), "Explain the cell.\n\nPoint out the salt bridge.")

    def test_reimport_preserves_images_only_for_matching_scene_identity(self):
        imported = [
            {"id": "scene-01", "title": "A new topic", "image_path": ""},
            {"id": "scene-02", "title": "Same topic", "image_path": ""},
        ]
        previous = [
            {"id": "scene-01", "title": "Old topic", "image_path": "media/old.jpg"},
            {"id": "scene-02", "title": "Same topic", "image_path": "media/right.jpg"},
        ]

        result = app.preserve_scene_images(imported, previous)

        self.assertEqual(result[0]["image_path"], "")
        self.assertEqual(result[1]["image_path"], "media/right.jpg")

    def test_voice_chunks_fade_at_both_edges(self):
        smoothed = app.smooth_audio_chunk([1.0] * 480, 24000)

        self.assertAlmostEqual(float(smoothed[0]), 0.0)
        self.assertAlmostEqual(float(smoothed[-1]), 0.0)
        self.assertGreater(float(smoothed[250]), 0.9)

    def test_audio_timeline_inserts_transition_silence_between_scenes(self):
        self.assertEqual(
            app.audio_timeline_entries(["voice-01.wav", "voice-02.wav"], "transition-silence.wav"),
            ["voice-01.wav", "transition-silence.wav", "voice-02.wav"],
        )

    def test_storyboard_transition_styles_generate_safe_interpolation_filters(self):
        dissolve = app.transition_filter_graph("dissolve", 1.5)
        slide = app.transition_filter_graph("slide", 1.5)

        self.assertIn("xfade=transition=fade:duration=1.500", dissolve)
        self.assertIn("xfade=transition=slideleft:duration=1.500", slide)
        self.assertIn("xfade=transition=fade", app.transition_filter_graph("unknown", 1.5))

    def test_formula_pronunciation_and_pause_segments(self):
        segments = app.narration_segments("Mix NaCl with water, then use p_A = x_A times p_A^0.")
        formulas = [text for text, is_formula in segments if is_formula]
        self.assertEqual(formulas, ["N A C L", "p A equals x A times p A naught"])
        adjacent_terms = app.narration_segments("The relation is p_A = x_A p_A^0.")
        self.assertIn("p A equals x A times p A naught", [text for text, formula in adjacent_terms if formula])

    def test_chemical_counts_are_spoken(self):
        self.assertEqual(app.normalize_formula("H2O"), "H two O")
        self.assertEqual(app.chemical_formula_speech("NASA"), "")

    def test_voice_settings_are_limited_to_supported_choices(self):
        settings = app.clean_voice_settings({"voice": "not-a-voice", "pace_wpm": 999,
                                             "music_volume": 3, "ambient_path": "../../private.wav"})
        self.assertEqual(settings["voice"], "af_heart")
        self.assertEqual(settings["pace_wpm"], 140)
        self.assertEqual(settings["music_volume"], 0.2)
        self.assertEqual(settings["ambient_path"], "")

    def test_default_pace_targets_137_words_per_minute(self):
        settings = app.default_voice_settings()
        speed = app.KOKORO_BASE_SPEED * settings["pace_wpm"] / app.KOKORO_BASE_WPM
        self.assertAlmostEqual(speed, 0.84)

    def test_music_mix_ducks_bed_under_voice(self):
        graph = app.audio_mix_filter(12.345, 0.12)
        self.assertIn("[1:a]aresample=44100", graph)
        self.assertIn("[2:a]aresample=44100", graph)
        self.assertIn("sidechaincompress", graph)
        self.assertIn("amix=inputs=2", graph)
        self.assertIn("volume=0.120", graph)
        self.assertIn("atrim=duration=12.345", graph)


if __name__ == "__main__":
    unittest.main()