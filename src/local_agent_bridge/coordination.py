"""Cross-process serialization of usage-consuming agent executions.

Version 0.1 serializes Codex CLI execution across all local applications by
default: only one ``codex exec`` runs at a time on this machine.  The lock is
an OS-level file lock (``msvcrt.locking`` on Windows, ``fcntl.flock`` on
POSIX) that the operating system releases automatically when the holding
process exits, so a crashed application can never wedge the queue.
"""

from __future__ import annotations

import os
import time
from threading import Event
from contextlib import contextmanager
from pathlib import Path
from typing import IO, Iterator

from .errors import BackendBusyError

if os.name == "nt":
    import msvcrt
else:  # pragma: no cover - exercised only on POSIX hosts
    import fcntl


def default_lock_directory() -> Path:
    """Well-known per-user directory shared by every local application."""

    return Path.home() / ".local-agent-bridge" / "locks"


def default_codex_lock_path() -> Path:
    return default_lock_directory() / "codex-cli.lock"


def _try_lock(handle: IO[bytes]) -> bool:
    if os.name == "nt":
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False
    try:  # pragma: no cover - exercised only on POSIX hosts
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:  # pragma: no cover
        return False


def _unlock(handle: IO[bytes]) -> None:
    if os.name == "nt":
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        return
    try:  # pragma: no cover - exercised only on POSIX hosts
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:  # pragma: no cover
        pass


class CrossProcessLock:
    """A non-reentrant, advisory, cross-process lock backed by one file.

    The lock file itself carries no data and is never deleted; holding the
    OS-level byte lock is the only signal.  If the holder dies, the OS drops
    the lock when the file handle is closed by process teardown.
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._handle: IO[bytes] | None = None

    @property
    def is_held(self) -> bool:
        return self._handle is not None

    def try_acquire(self) -> bool:
        """Attempt to take the lock without waiting."""

        if self._handle is not None:
            raise RuntimeError("CrossProcessLock is not reentrant")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+b")
        if _try_lock(handle):
            self._handle = handle
            return True
        handle.close()
        return False

    def acquire(self, timeout_seconds: float = 0.0, *, poll_interval: float = 0.1, cancel_event: Event | None = None) -> bool:
        """Take the lock, waiting up to ``timeout_seconds``. Returns success."""

        deadline = time.monotonic() + max(0.0, float(timeout_seconds))
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise InterruptedError("The user cancelled this run.")
            if self.try_acquire():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))

    def release(self) -> None:
        """Release the lock; safe to call when the lock is not held."""

        handle, self._handle = self._handle, None
        if handle is None:
            return
        try:
            _unlock(handle)
        finally:
            handle.close()

    @contextmanager
    def hold(self, timeout_seconds: float = 0.0, *, cancel_event: Event | None = None) -> Iterator[None]:
        """Context manager that raises :class:`BackendBusyError` when busy."""

        if not self.acquire(timeout_seconds, cancel_event=cancel_event):
            raise BackendBusyError(
                "Another local application is currently running an agent execution. "
                f"Waited {timeout_seconds:g} seconds for the lock at {self.path}."
            )
        try:
            yield
        finally:
            self.release()


__all__ = [
    "CrossProcessLock",
    "default_codex_lock_path",
    "default_lock_directory",
]
