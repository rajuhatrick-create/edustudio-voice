"""Local stdio MCP tools for the EduStudio ChatGPT desktop plugin."""
from __future__ import annotations

import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DB_PATH = PROJECT_ROOT / "data" / "edustudio.sqlite3"
PROTOCOL_VERSION = "2024-11-05"


def database() -> sqlite3.Connection:
    if not DB_PATH.is_file():
        raise RuntimeError("EduStudio database not found. Start EduStudio once to initialize it.")
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def list_episodes(board_id: str = "cbse", class_number: int = 12) -> list[dict[str, Any]]:
    if board_id not in {"cbse", "icse_isc", "tn_state"} or not 1 <= class_number <= 12:
        raise ValueError("Choose CBSE, ICSE/ISC, or Tamil Nadu State Board, and a class from 1 to 12.")
    with closing(database()) as db:
        rows = db.execute(
            """SELECT e.id AS episode_id, e.title AS chapter_title, e.status,
                      s.name AS subject, s.board_id, s.class_number,
                      c.chapter_number,
                      EXISTS(SELECT 1 FROM episode_scripts x WHERE x.episode_id=e.id) AS has_script
                 FROM episodes e
                 JOIN chapters c ON c.id=e.chapter_id
                 JOIN subjects s ON s.id=c.subject_id
                WHERE s.board_id=? AND s.class_number=?
                ORDER BY s.name,c.chapter_number""",
            (board_id, class_number),
        ).fetchall()
        return [dict(row) for row in rows]


def episode_context(episode_id: int) -> dict[str, Any]:
    with closing(database()) as db:
        row = db.execute(
            """SELECT e.id AS episode_id,e.title AS chapter_title,e.status,
                      s.name AS subject,s.board_id,s.class_number,c.chapter_number,c.source_note
                 FROM episodes e JOIN chapters c ON c.id=e.chapter_id
                 JOIN subjects s ON s.id=c.subject_id WHERE e.id=?""",
            (episode_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Episode not found.")
        return dict(row)


def save_script(episode_id: int, content: str) -> dict[str, Any]:
    content = content.strip()
    if not content or len(content) > 100_000:
        raise ValueError("Script must contain text and stay under 100,000 characters.")
    with closing(database()) as db, db:
        if not db.execute("SELECT 1 FROM episodes WHERE id=?", (episode_id,)).fetchone():
            raise ValueError("Episode not found.")
        db.execute(
            """INSERT INTO episode_scripts(episode_id,content,version,generated_by)
               VALUES(?,?,1,'external-chatgpt')
               ON CONFLICT(episode_id) DO UPDATE SET
                 content=excluded.content,
                 version=episode_scripts.version+1,
                 generated_at=CURRENT_TIMESTAMP,
                 generated_by=excluded.generated_by""",
            (episode_id, content),
        )
        db.execute(
            """UPDATE stages SET status='complete',notes='Script supplied through ChatGPT local plugin; teacher review required.',
               updated_at=CURRENT_TIMESTAMP WHERE episode_id=? AND stage='script'""",
            (episode_id,),
        )
        db.execute(
            "UPDATE episodes SET status='producing',updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (episode_id,),
        )
        db.execute(
            "UPDATE quality_checks SET status='pending',evidence='',reviewed_at=NULL WHERE episode_id=?",
            (episode_id,),
        )
        db.execute("DELETE FROM manual_publications WHERE episode_id=?", (episode_id,))
        return {"episode_id": episode_id, "saved": True, "characters": len(content)}


TOOLS = [
    {
        "name": "edustudio_list_episodes",
        "description": "List EduStudio chapter episodes for a board and class. Returns IDs so the user can choose an episode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "board_id": {"type": "string", "enum": ["cbse", "icse_isc", "tn_state"], "default": "cbse"},
                "class_number": {"type": "integer", "minimum": 1, "maximum": 12, "default": 12},
            },
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "edustudio_get_episode_context",
        "description": "Get the selected chapter title, subject, board, class, and syllabus source note for script drafting.",
        "inputSchema": {
            "type": "object",
            "properties": {"episode_id": {"type": "integer", "minimum": 1}},
            "required": ["episode_id"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "edustudio_save_script",
        "description": "Save a user-approved ChatGPT script into the chosen EduStudio episode. This overwrites the current script and resets quality checks; call only when the user explicitly asks to save it.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "episode_id": {"type": "integer", "minimum": 1},
                "content": {"type": "string", "minLength": 1, "maxLength": 100000},
            },
            "required": ["episode_id", "content"],
            "additionalProperties": False,
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False, "openWorldHint": False},
    },
]


def call_tool(name: str, args: dict[str, Any]) -> Any:
    if name == "edustudio_list_episodes":
        return list_episodes(args.get("board_id", "cbse"), int(args.get("class_number", 12)))
    if name == "edustudio_get_episode_context":
        return episode_context(int(args["episode_id"]))
    if name == "edustudio_save_script":
        return save_script(int(args["episode_id"]), str(args["content"]))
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
            "serverInfo": {"name": "edustudio-local", "version": "1.0.0"},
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
            response(request_id, {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False)}], "isError": False})
        except (ValueError, KeyError, TypeError, RuntimeError, sqlite3.Error) as exc:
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
