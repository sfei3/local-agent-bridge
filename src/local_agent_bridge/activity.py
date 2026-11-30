"""Bounded, per-user activity history, enabled by starting the local console."""

from __future__ import annotations

import os
import sqlite3
import time
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from .contracts import AgentRunRequest, AgentRunResult
from .safety import sanitize_diagnostic_text


def data_directory() -> Path:
    configured = os.environ.get("LOCAL_AGENT_BRIDGE_DATA")
    return Path(configured) if configured else Path.home() / ".local-agent-bridge"


def initialize_history() -> None:
    directory = data_directory()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(directory / "activity.sqlite3")) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY, finished REAL, app TEXT, model TEXT, ok INTEGER,
            duration REAL, failure TEXT, input_tokens INTEGER, output_tokens INTEGER
        )""")


def record_result(request: AgentRunRequest, result: AgentRunResult) -> None:
    """Observability is best effort and cannot turn a returned run into a failure."""
    try:
        path = data_directory() / "activity.sqlite3"
        if not path.is_file():
            return
        usage = result.evidence.get("usage")
        usage = usage if isinstance(usage, Mapping) else {}

        def token_count(key: str) -> int | None:
            value = usage.get(key)
            return value if type(value) is int and 0 <= value < 2**63 else None

        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw",
                                     uri=True, timeout=0.25)) as db, db:
            db.execute("""INSERT INTO runs
                (finished, app, model, ok, duration, failure, input_tokens, output_tokens)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (
                time.time(), sanitize_diagnostic_text(request.app_id)[:128],
                sanitize_diagnostic_text(result.model)[:128] if result.model else None,
                int(result.ok), result.duration_seconds,
                sanitize_diagnostic_text(result.failure_code)[:128] if result.failure_code else None,
                token_count("input_tokens"), token_count("output_tokens"),
            ))
            db.execute("DELETE FROM runs WHERE id <= (SELECT MAX(id) - 200 FROM runs)")
    except (sqlite3.Error, OSError, ValueError, TypeError, OverflowError, RuntimeError):
        return


def recent_runs() -> list[dict]:
    with closing(sqlite3.connect(data_directory() / "activity.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        return [dict(row) for row in db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 200")]
