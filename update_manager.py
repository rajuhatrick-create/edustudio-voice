"""Safe fast-forward updates for the local EduStudio-Voice checkout."""
import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
BRANCH = "main"
EXPECTED_ORIGIN = re.compile(
    r"^(?:https://(?:[^/@]+@)?github\.com/|ssh://git@github\.com/|git@github\.com:)"
    r"rajuhatrick-create/edustudio-voice(?:\.git)?/?$",
    re.IGNORECASE,
)


class UpdateError(RuntimeError):
    pass


def _run_git(root, *args, timeout=60):
    try:
        result = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True,
            timeout=timeout, check=False,
        )
    except FileNotFoundError as exc:
        raise UpdateError("Git is not installed or is not available on PATH.") from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateError("The GitHub update check timed out. Check your internet connection and try again.") from exc
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise UpdateError(detail[-700:] or "A Git update command failed.")
    return result.stdout.strip()


def _install_requirements(root):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check",
             "--no-input", "-r", str(Path(root) / "requirements.txt")],
            cwd=root, capture_output=True, text=True, timeout=1800, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"installed": False, "error": str(exc)[:700]}
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        return {"installed": False, "error": detail[-700:] or "Package installation failed."}
    return {"installed": True}


def _ensure_app_idle(root):
    port = int(os.environ.get("EDUSTUDIO_PORT", "8768"))
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as response:
            status = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise UpdateError("Could not verify the local EduStudio status before updating.") from exc
    except URLError:
        return
    except (TimeoutError, ValueError, OSError) as exc:
        raise UpdateError("Could not verify the local EduStudio status before updating.") from exc

    if not isinstance(status, dict) or "renderer_version" not in status:
        raise UpdateError("The configured local port is not serving EduStudio; update was cancelled.")
    worker_stage = str(status.get("voice_worker_stage", ""))
    stage = str(status.get("stage", ""))
    if status.get("rendering") or worker_stage.startswith(("Loading local ", "Synthesizing with the loaded local ")) \
            or stage.startswith(("Loading local ", "Synthesizing with the loaded local ")):
        raise UpdateError("Wait until rendering and voice synthesis finish before installing an update.")


def check_for_updates(root=ROOT):
    root = Path(root).resolve()
    origin = _run_git(root, "remote", "get-url", "origin")
    if not EXPECTED_ORIGIN.fullmatch(origin):
        raise UpdateError("The configured origin is not the EduStudio-Voice GitHub repository.")

    branch = _run_git(root, "branch", "--show-current")
    if branch != BRANCH:
        raise UpdateError(f"Updates are only supported on the {BRANCH} branch; this checkout is on {branch or 'detached HEAD'}.")

    local_changes = _run_git(root, "status", "--porcelain", "--untracked-files=normal")
    _run_git(root, "fetch", "--quiet", "origin", BRANCH, timeout=180)
    current = _run_git(root, "rev-parse", "--short", "HEAD")
    latest = _run_git(root, "rev-parse", "--short", "FETCH_HEAD")
    ahead_behind = _run_git(root, "rev-list", "--left-right", "--count", f"HEAD...FETCH_HEAD")
    try:
        ahead, behind = (int(value) for value in ahead_behind.split())
    except (TypeError, ValueError) as exc:
        raise UpdateError("Git returned an unreadable update status.") from exc

    update_available = behind > 0
    blocked_reason = ""
    if local_changes:
        blocked_reason = "Local source changes are present. Commit or safely save them before updating."
    elif ahead:
        blocked_reason = "This checkout contains local commits and cannot be fast-forwarded automatically."
    return {
        "current_commit": current,
        "latest_commit": latest,
        "update_available": update_available,
        "can_update": update_available and not blocked_reason,
        "blocked_reason": blocked_reason,
        "message": ("An update is available." if update_available else "EduStudio is up to date."),
    }


def apply_updates(root=ROOT):
    root = Path(root).resolve()
    _ensure_app_idle(root)
    status = check_for_updates(root)
    if not status["update_available"]:
        return {**status, "updated": False, "dependencies_installed": True, "restart_required": False}
    if not status["can_update"]:
        raise UpdateError(status["blocked_reason"])

    previous_commit = status["current_commit"]
    _run_git(root, "merge", "--ff-only", "FETCH_HEAD", timeout=180)
    updated_commit = _run_git(root, "rev-parse", "--short", "HEAD")
    if updated_commit != status["latest_commit"]:
        raise UpdateError("The checkout did not reach the fetched GitHub commit; no further update steps were run.")

    dependencies = _install_requirements(root)
    return {
        **status,
        "updated": True,
        "previous_commit": previous_commit,
        "current_commit": updated_commit,
        "dependencies_installed": dependencies["installed"],
        "dependency_error": dependencies.get("error", ""),
        "restart_required": True,
        "message": ("Update installed. Restart EduStudio to load the new version."
                    if dependencies["installed"] else
                    "Source updated, but package installation failed. Run start-edustudio.bat, then restart EduStudio."),
    }


def _write_scheduled_log(message):
    log_path = ROOT / "update-check.log"
    timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with log_path.open("a", encoding="utf-8") as log:
        log.write(f"[{timestamp}] {message}\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Check or install EduStudio-Voice GitHub updates.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Check GitHub without installing changes.")
    mode.add_argument("--scheduled", action="store_true", help="Scheduled check and safe fast-forward install.")
    args = parser.parse_args(argv)
    try:
        result = apply_updates() if args.scheduled else check_for_updates()
        output = json.dumps(result, ensure_ascii=False)
        if args.scheduled:
            _write_scheduled_log(output)
        print(output)
        return 0
    except (UpdateError, OSError) as exc:
        message = str(exc)[:900]
        if args.scheduled:
            try:
                _write_scheduled_log(f"Update check failed: {message}")
            except OSError:
                pass
        print(json.dumps({"error": message}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())