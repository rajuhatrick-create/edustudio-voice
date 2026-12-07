import base64
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app

PLUGIN_DIR = Path(__file__).resolve().parents[1] / "plugins" / "edustudio-chatgpt"
if str(PLUGIN_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGIN_DIR))
import server as bridge


class ChatGPTBridgeTests(unittest.TestCase):
    def local_project(self, root):
        data = root / "data"
        media = root / "media" / "studio"
        data.mkdir(parents=True)
        (media / "images").mkdir(parents=True)
        return data, media, data / "project.json"

    def patch_project(self, root, data, media, project):
        return patch.multiple(app, ROOT=root, DATA=data, MEDIA=media, PROJECT=project)

    def test_only_script_and_storyboard_image_tools_are_exposed(self):
        self.assertEqual({tool["name"] for tool in bridge.TOOLS}, {
            "edustudio_get_project", "edustudio_save_script",
            "edustudio_get_scene_image", "edustudio_save_scene_image",
            "edustudio_attach_downloaded_image",
        })

    def test_get_project_returns_scene_script_and_image_availability(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            with self.patch_project(root, data, media, project_file):
                app.save_project({"title": "Lesson", "script": "Script text", "scenes": [
                    {"id": "scene-01", "title": "Opening", "narration": "Explain this.",
                     "visual_note": "Show a molecule.", "image_path": ""},
                ]})

                result = bridge.project_for_chatgpt()

        self.assertEqual(result["title"], "Lesson")
        self.assertEqual(result["script"], "Script text")
        self.assertFalse(result["scenes"][0]["has_image"])
        self.assertEqual(result["scenes"][0]["narration"], "Explain this.")

    def test_save_script_uses_native_importer_and_preserves_matching_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            image = media / "images" / "scene-01.jpg"
            image.write_bytes(b"\xff\xd8\xfftest")
            script = "SCENE 01 — Opening (00:00 – 01:00)\nPRESENTER: \"Welcome.\"\n[VISUAL] A molecule"
            with self.patch_project(root, data, media, project_file):
                app.save_project({"title": "Lesson", "script": "Old script", "scenes": [
                    {"id": "scene-01", "title": "Opening", "narration": "Old line.",
                     "visual_note": "", "image_path": "media/studio/images/scene-01.jpg"},
                ]})

                result = bridge.save_script(script)
                saved = app.load_project()

        self.assertEqual(result["scene_count"], 1)
        self.assertEqual(saved["script"], script)
        self.assertEqual(saved["scenes"][0]["narration"], "Welcome.")
        self.assertEqual(saved["scenes"][0]["image_path"], "media/studio/images/scene-01.jpg")

    def test_save_and_read_scene_image_round_trip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            image_data = b"\x89PNG\r\n\x1a\n" + b"valid test image bytes"
            with self.patch_project(root, data, media, project_file):
                app.save_project({"scenes": [{"id": "scene-01", "title": "Opening"}]})

                saved = bridge.save_scene_image("scene-01", base64.b64encode(image_data).decode("ascii"))
                image = bridge.get_scene_image("scene-01")
                project = app.load_project()

        self.assertEqual(saved["mime_type"], "image/png")
        self.assertEqual(image.data, image_data)
        self.assertEqual(image.mime_type, "image/png")
        self.assertEqual(project["scenes"][0]["image_path"], "media/studio/images/scene-01.png")

    def test_attach_downloaded_image_reads_only_downloads_and_keeps_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            downloads = root / "Downloads"
            downloads.mkdir()
            source = downloads / "generated.png"
            image_data = b"\x89PNG\r\n\x1a\nChatGPT image"
            source.write_bytes(image_data)
            with self.patch_project(root, data, media, project_file), \
                    patch.object(Path, "home", return_value=root):
                app.save_project({"scenes": [{"id": "scene-01", "title": "Opening"}]})

                result = bridge.attach_downloaded_image("scene-01", "generated.png")

            self.assertTrue(source.is_file())
            self.assertEqual(result["mime_type"], "image/png")
            self.assertEqual((media / "images" / "scene-01.png").read_bytes(), image_data)

            with patch.object(Path, "home", return_value=root), self.assertRaisesRegex(ValueError, "by filename"):
                bridge.attach_downloaded_image("scene-01", "../outside.png")

    def test_mcp_image_call_returns_an_image_content_block(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            image_data = b"\xff\xd8\xfftest image"
            image_path = media / "images" / "scene-01.jpg"
            image_path.write_bytes(image_data)
            with self.patch_project(root, data, media, project_file):
                app.save_project({"scenes": [{"id": "scene-01", "title": "Opening",
                                               "image_path": "media/studio/images/scene-01.jpg"}]})
                output = io.StringIO()
                with patch("sys.stdout", output):
                    bridge.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                   "params": {"name": "edustudio_get_scene_image",
                                              "arguments": {"scene_id": "scene-01"}}})
                result = json.loads(output.getvalue())

        image_content = result["result"]["content"][1]
        self.assertEqual(image_content["type"], "image")
        self.assertEqual(image_content["mimeType"], "image/jpeg")
        self.assertEqual(base64.b64decode(image_content["data"]), image_data)

    def test_existing_scene_image_requires_explicit_replacement(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            image_data = b"\xff\xd8\xffreplacement"
            with self.patch_project(root, data, media, project_file):
                app.save_project({"scenes": [{"id": "scene-01", "title": "Opening",
                                               "image_path": "media/studio/images/old.jpg"}]})

                with self.assertRaisesRegex(ValueError, "Ask the user"):
                    bridge.save_scene_image("scene-01", base64.b64encode(image_data).decode("ascii"))

                saved = bridge.save_scene_image("scene-01", base64.b64encode(image_data).decode("ascii"), True)

        self.assertTrue(saved["saved"])

    def test_image_upload_rejects_invalid_bytes_and_scene_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            data, media, project_file = self.local_project(root)
            with self.patch_project(root, data, media, project_file):
                app.save_project({"scenes": [{"id": "scene-01", "title": "Opening"}]})

                with self.assertRaisesRegex(ValueError, "valid JPEG"):
                    bridge.save_scene_image("scene-01", base64.b64encode(b"not an image").decode("ascii"))
                with self.assertRaisesRegex(ValueError, "valid EduStudio scene ID"):
                    bridge.save_scene_image("../outside", base64.b64encode(b"\xff\xd8\xfftest").decode("ascii"))


if __name__ == "__main__":
    unittest.main()