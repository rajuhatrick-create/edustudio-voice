"""Interfaces for optional free/local production tools; none are connected by default."""
from typing import Protocol


class ScriptWriter(Protocol):
    def create_script(self, board: str, grade: int, subject: str, chapter: str) -> str: ...


class VisualCreator(Protocol):
    def create_visuals(self, script: str, output_dir: str) -> list[str]: ...


class Narrator(Protocol):
    def synthesize(self, script: str, output_dir: str) -> list[str]: ...


class Animator(Protocol):
    def animate(self, assets: list[str], narration: list[str], output_dir: str) -> list[str]: ...


class Renderer(Protocol):
    def render(self, assets: list[str], output_path: str) -> str: ...


class Publisher(Protocol):
    def upload_public(self, video_path: str, title: str, explicit_approval_id: int) -> str: ...


class NotConfigured:
    """Safe default: the workflow cannot pretend to have generated or published anything."""
    def __getattr__(self, name):
        raise RuntimeError("No local adapter is configured. No external provider or account is connected.")
