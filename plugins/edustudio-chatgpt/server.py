"""Local stdio MCP tools for EduStudio scripts and storyboard images."""
from __future__ import annotations

import base64
import binascii
import json
import re
import secrets
import sys
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import app

PROTOCOL_VERSION = "2024-11-05"
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_IMAGE_BASE64_CHARS = ((MAX_IMAGE_BYTES + 2) // 3) * 4
SCENE_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,48}\Z")


class ImageResult:
    def __init__(self, data: bytes, mime_type: str, scene_id: str):
        self.data = data
        self.mime_type = mime_type
        self.scene_id = scene_id


def scene_for(project: dict[str, Any], scene_id: str) -> dict[str, Any]:
    if not SCENE_ID_RE.fullmatch(scene_id):
        raise ValueError("Choose a valid EduStudio scene ID.")
    for scene in project.get("scenes", []):
        if scene.get("id") == scene_id:
            return scene
    raise ValueError("Scene not found in the current EduStudio project.")


def image_file(scene: dict[str, Any]) -> Path:
    image_path = str(scene.get("image_path", ""))
    if not image_path:
        raise ValueError("This scene does not have a saved storyboard image.")
    target = (app.ROOT / image_path).resolve()
    image_dir = (app.MEDIA / "images").resolve()
    if (not image_dir.is_relative_to(app.MEDIA.resolve()) or not target.is_relative_to(image_dir)
            or not target.is_file()):
        raise ValueError("The scene image is missing or is outside EduStudio image storage.")
    if target.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("The scene image is larger than 12 MB and cannot be sent to ChatGPT.")
    return target


def image_mime_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("Use a valid JPEG, PNG, or WebP image.")


def project_for_chatgpt() -> dict[str, Any]:
    project = app.load_project()
    scenes = []
    for scene in project.get("scenes", []):
        try:
            saved_image = image_file(scene)
            has_image = True
            image_path = saved_image.relative_to(app.ROOT.resolve()).as_posix()
        except (ValueError, OSError):
            has_image = False
            image_path = ""
        scenes.append({
            "id": scene.get("id", ""),
            "title": scene.get("title", ""),
            "narration": scene.get("narration", ""),
            "extra_narration": scene.get("extra_narration", ""),
            "visual_note": scene.get("visual_note", ""),
            "has_image": has_image,
            "image_path": image_path,
        })
    return {"title": project.get("title", "Untitled lesson"),
            "script": project.get("script", ""), "scenes": scenes}


def save_script(content: str, title: str | None = None) -> dict[str, Any]:
    content = content.strip()
    if not content or len(content) > 200_000:
        raise ValueError("Script must contain text and stay under 200,000 characters.")
    current = app.load_project()
    project = app.import_project(content, title or current.get("title", "Untitled lesson"),
                                 current.get("scenes", []))
    return {"saved": True, "title": project["title"], "characters": len(content),
            "scene_count": len(project["scenes"]),
            "scenes": [{"id": scene["id"], "title": scene["title"]} for scene in project["scenes"]]}


def get_scene_image(scene_id: str) -> ImageResult:
    scene = scene_for(app.load_project(), scene_id)
    target = image_file(scene)
    data = target.read_bytes()
    return ImageResult(data, image_mime_type(data), scene_id)


def save_scene_image(scene_id: str, image_base64: str, replace_existing: bool = False) -> dict[str, Any]:
    if not isinstance(image_base64, str) or len(image_base64) > MAX_IMAGE_BASE64_CHARS:
        raise ValueError("Storyboard images must be under 12 MB.")
    try:
        data = base64.b64decode(image_base64, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("The storyboard image data is not valid base64.") from exc
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Storyboard images must be non-empty and under 12 MB.")
    mime_type = image_mime_type(data)
    project = app.load_project()
    scene = scene_for(project, scene_id)
    if scene.get("image_path") and not replace_existing:
        raise ValueError("This scene already has an image. Ask the user before replacing it.")

    extension = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}[mime_type]
    image_dir = app.MEDIA / "images"
    image_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = image_dir.resolve()
    if not resolved_dir.is_relative_to(app.MEDIA.resolve()):
        raise ValueError("EduStudio image storage must stay inside the local media folder.")
    target = resolved_dir / f"{scene_id}.{extension}"
    temporary = resolved_dir / f".{scene_id}-{secrets.token_hex(8)}.tmp"
    try:
        temporary.write_bytes(data)
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    scene["image_path"] = target.relative_to(app.ROOT.resolve()).as_posix()
    app.save_project(project)
    return {"saved": True, "scene_id": scene_id, "image_path": scene["image_path"],
            "mime_type": mime_type, "bytes": len(data)}


def attach_downloaded_image(scene_id: str, file_name: str, replace_existing: bool = False) -> dict[str, Any]:
    if not isinstance(file_name, str) or Path(file_name).name != file_name or file_name in {".", ".."}:
        raise ValueError("Choose an image by filename from your Downloads folder, not a path.")
    extensions = {".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                  ".png": "image/png", ".webp": "image/webp"}
    extension = Path(file_name).suffix.lower()
    if extension not in extensions:
        raise ValueError("Choose a JPEG, PNG, or WebP file from Downloads.")
    downloads = (Path.home() / "Downloads").resolve()
    source = (downloads / file_name).resolve()
    if not source.is_relative_to(downloads) or not source.is_file():
        raise ValueError("The named image was not found inside your Downloads folder.")
    if source.stat().st_size > MAX_IMAGE_BYTES:
        raise ValueError("Storyboard images must be under 12 MB.")
    data = source.read_bytes()
    if len(data) > MAX_IMAGE_BYTES or image_mime_type(data) != extensions[extension]:
        raise ValueError("The downloaded file extension does not match a valid JPEG, PNG, or WebP image.")
    return save_scene_image(scene_id, base64.b64encode(data).decode("ascii"), replace_existing)


TOOLS = [
    {
        "name": "edustudio_get_project",
        "description": "Read the current EduStudio project script and scene text, visual notes, and storyboard-image availability. Read-only; does not render video or touch narration settings.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "edustudio_save_script",
        "description": "Save a user-approved script into the current EduStudio project and split it into scenes using EduStudio's script importer. This replaces the current script; call only when the user explicitly asks to save it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {"type": "string", "minLength": 1, "maxLength": 200000},
                "title": {"type": "string", "maxLength": 180},
            },
            "required": ["content"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    },
    {
        "name": "edustudio_get_scene_image",
        "description": "Read one saved storyboard image from the current EduStudio scene and return it as image content for ChatGPT to inspect. Reads only image files inside EduStudio media storage, up to 12 MB.",
        "inputSchema": {
            "type": "object",
            "properties": {"scene_id": {"type": "string", "minLength": 1, "maxLength": 48}},
            "required": ["scene_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "edustudio_save_scene_image",
        "description": "Attach a user-provided JPEG, PNG, or WebP image (base64 encoded, under 12 MB) to a scene in the current EduStudio project. Replacing an existing scene image requires replace_existing=true and explicit user approval. Does not generate images or render video.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scene_id": {"type": "string", "minLength": 1, "maxLength": 48},
                "image_base64": {"type": "string", "minLength": 1, "maxLength": MAX_IMAGE_BASE64_CHARS},
                "replace_existing": {"type": "boolean", "default": False},
            },
            "required": ["scene_id", "image_base64"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    },
    {
        "name": "edustudio_attach_downloaded_image",
        "description": "Attach a JPEG, PNG, or WebP file by filename from the user's Downloads folder to a current EduStudio scene. The source file is never moved or deleted and must be under 12 MB. Replacing an existing scene image requires replace_existing=true and explicit user approval.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scene_id": {"type": "string", "minLength": 1, "maxLength": 48},
                "file_name": {"type": "string", "minLength": 1, "maxLength": 180},
                "replace_existing": {"type": "boolean", "default": False},
            },
            "required": ["scene_id", "file_name"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "idempotentHint": False, "openWorldHint": False},
    },
]


def call_tool(name: str, args: dict[str, Any]) -> Any:
    if name == "edustudio_get_project":
        return project_for_chatgpt()
    if name == "edustudio_save_script":
        return save_script(str(args["content"]), args.get("title"))
    if name == "edustudio_get_scene_image":
        return get_scene_image(str(args["scene_id"]))
    if name == "edustudio_save_scene_image":
        return save_scene_image(str(args["scene_id"]), args["image_base64"],
                                bool(args.get("replace_existing", False)))
    if name == "edustudio_attach_downloaded_image":
        return attach_downloaded_image(str(args["scene_id"]), str(args["file_name"]),
                                       bool(args.get("replace_existing", False)))
    raise ValueError("Unknown EduStudio tool.")


def response(request_id: Any, result: Any = None, error: dict[str, Any] | None = None) -> None:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": request_id}
    message["error" if error else "result"] = error if error else result
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def handle(message: dict[str, Any]) -> None:
    method = message.get("method")
    request_id = message.get("id")
    if method == "notifications/initialized" or method == "notifications/cancelled":
        return
    if request_id is None:
        return
    params = message.get("params") or {}
    if method == "initialize":
        response(request_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "edustudio-local", "version": "2.0.0"},
        })
        return
    if method == "ping":
        response(request_id, {})
        return
    if method == "tools/list":
        response(request_id, {"tools": TOOLS})
        return
    if method == "tools/call":
        try:
            result = call_tool(str(params.get("name", "")), params.get("arguments") or {})
            if isinstance(result, ImageResult):
                response(request_id, {"content": [
                    {"type": "text", "text": f"Storyboard image for scene {result.scene_id}."},
                    {"type": "image", "data": base64.b64encode(result.data).decode("ascii"),
                     "mimeType": result.mime_type},
                ], "isError": False})
                return
            response(request_id, {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "isError": False})
        except (ValueError, KeyError, TypeError, RuntimeError, OSError) as exc:
            response(request_id, {"content": [{"type": "text", "text": str(exc)}], "isError": True})
        return
    response(request_id, error={"code": -32601, "message": "Method not found"})


def main() -> None:
    for line in sys.stdin:
        try:
            handle(json.loads(line))
        except json.JSONDecodeError:
            continue
        except Exception as exc:  # Keep protocol errors on stdout; diagnostics go to stderr.
            print(f"EduStudio plugin error: {exc}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
