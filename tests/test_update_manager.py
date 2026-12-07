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
import update_manager


class UpdateManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.commands = []
        self.merged = False
        self.local_changes = ""
        self.ahead_behind = "0 2"

    def tearDown(self):
        self.temp_dir.cleanup()

    def fake_git(self, _root, *args, timeout=60):
        self.commands.append(args)
        if args == ("remote", "get-url", "origin"):
            return "https://rajuhatrick-create@github.com/rajuhatrick-create/edustudio-voice.git"
        if args == ("branch", "--show-current"):
            return "main"
        if args == ("status", "--porcelain", "--untracked-files=normal"):
            return self.local_changes
        if args[:1] == ("fetch",):
            return ""
        if args[:2] == ("rev-parse", "--short"):
            if args[-1] == "HEAD" and not self.merged:
                return "old1234"
            return "new5678"
        if args[:1] == ("rev-list",):
            return self.ahead_behind
        if args[:1] == ("merge",):
            self.merged = True
            return ""
        raise AssertionError(f"Unexpected git command: {args}")

    def test_check_reports_available_fast_forward_without_changing_checkout(self):
        with patch.object(update_manager, "_run_git", side_effect=self.fake_git):
            result = update_manager.check_for_updates(self.root)

        self.assertTrue(result["update_available"])
        self.assertTrue(result["can_update"])
        self.assertEqual(result["current_commit"], "old1234")
        self.assertEqual(result["latest_commit"], "new5678")
        self.assertFalse(any(command[0] == "merge" for command in self.commands))

    def test_check_refuses_local_changes_and_diverged_history(self):
        self.local_changes = " M app.py"
        with patch.object(update_manager, "_run_git", side_effect=self.fake_git):
            dirty = update_manager.check_for_updates(self.root)
        self.assertFalse(dirty["can_update"])
        self.assertIn("Local source changes", dirty["blocked_reason"])

        self.commands.clear()
        self.local_changes = ""
        self.ahead_behind = "1 2"
        with patch.object(update_manager, "_run_git", side_effect=self.fake_git):
            diverged = update_manager.check_for_updates(self.root)
        self.assertFalse(diverged["can_update"])
        self.assertIn("local commits", diverged["blocked_reason"])

    def test_apply_fast_forwards_and_installs_requirements(self):
        with patch.object(update_manager, "_ensure_app_idle"), \
                patch.object(update_manager, "_run_git", side_effect=self.fake_git), \
                patch.object(update_manager, "_install_requirements", return_value={"installed": True}) as install:
            result = update_manager.apply_updates(self.root)

        self.assertTrue(result["updated"])
        self.assertTrue(result["dependencies_installed"])
        self.assertTrue(result["restart_required"])
        self.assertTrue(self.merged)
        install.assert_called_once_with(self.root)

    def test_apply_does_not_merge_or_install_when_local_changes_exist(self):
        self.local_changes = " M app.py"
        with patch.object(update_manager, "_ensure_app_idle"), \
                patch.object(update_manager, "_run_git", side_effect=self.fake_git), \
                patch.object(update_manager, "_install_requirements") as install:
            with self.assertRaisesRegex(update_manager.UpdateError, "Local source changes"):
                update_manager.apply_updates(self.root)

        self.assertFalse(self.merged)
        install.assert_not_called()

    def test_apply_does_not_install_when_already_current(self):
        self.ahead_behind = "0 0"
        with patch.object(update_manager, "_ensure_app_idle"), \
                patch.object(update_manager, "_run_git", side_effect=self.fake_git), \
                patch.object(update_manager, "_install_requirements") as install:
            result = update_manager.apply_updates(self.root)

        self.assertFalse(result["updated"])
        self.assertFalse(self.merged)
        install.assert_not_called()

    def test_busy_voice_worker_blocks_update(self):
        response = unittest.mock.Mock()
        response.__enter__ = unittest.mock.Mock(return_value=response)
        response.__exit__ = unittest.mock.Mock(return_value=False)
        response.read.return_value = json.dumps({
            "renderer_version": 8,
            "rendering": False,
            "voice_worker_stage": "Synthesizing with the loaded local Kokoro voice",
        }).encode("utf-8")
        with patch.object(update_manager, "urlopen", return_value=response):
            with self.assertRaisesRegex(update_manager.UpdateError, "voice synthesis"):
                update_manager._ensure_app_idle(self.root)


class UpdateApiTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base_url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def test_check_endpoint_returns_commit_comparison(self):
        expected = {"current_commit": "old1234", "latest_commit": "new5678", "update_available": True,
                    "can_update": True, "blocked_reason": "", "message": "An update is available."}
        with patch.object(app.update_manager, "check_for_updates", return_value=expected):
            with urlopen(f"{self.base_url}/api/update/check", timeout=3) as response:
                result = json.loads(response.read().decode("utf-8"))

        self.assertEqual(result, expected)

    def test_apply_endpoint_refuses_while_rendering(self):
        app.RENDER_LOCK.acquire()
        try:
            request = Request(f"{self.base_url}/api/update/apply", data=b"{}", method="POST",
                              headers={"Content-Type": "application/json"})
            with self.assertRaises(HTTPError) as error:
                urlopen(request, timeout=3)
            self.assertEqual(error.exception.code, 409)
        finally:
            app.RENDER_LOCK.release()


if __name__ == "__main__":
    unittest.main()