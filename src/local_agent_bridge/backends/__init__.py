"""Execution backends. Version 0.1 ships exactly one: the Codex CLI."""

from .base import AgentBackend
from .codex_cli import CodexCLIBackend

__all__ = ["AgentBackend", "CodexCLIBackend"]
