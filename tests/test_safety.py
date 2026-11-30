from __future__ import annotations

import os
import threading
from hashlib import sha256
from pathlib import Path

import pytest

from local_agent_bridge import PathSafetyError, ResourceLimitError
from local_agent_bridge import safety


def test_safe_join_rejects_traversal_and_absolute_paths(tmp_path: Path) -> None:
    assert safety.safe_join(tmp_path, "sub/file.txt") == (tmp_path / "sub" / "file.txt").resolve()
    with pytest.raises(PathSafetyError):
        safety.safe_join(tmp_path, "../escape.txt")
    with pytest.raises(PathSafetyError):
        safety.safe_join(tmp_path, "C:/absolute/path.txt")


def test_ensure_contained_proves_membership(tmp_path: Path) -> None:
    inside = tmp_path / "inside.txt"
    assert safety.ensure_contained(tmp_path, inside) == inside.resolve()
    with pytest.raises(PathSafetyError):
        safety.ensure_contained(tmp_path, tmp_path.parent / "outside.txt")


def test_build_child_environment_strips_secret_shaped_variables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PATH", "C:/bin")
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    monkeypatch.setenv("SOMETHING_SECRET", "secret")
    monkeypatch.setenv("MY_PASSWORD", "secret")
    monkeypatch.setenv("SERVICE_ACCESS_KEY", "secret")
    monkeypatch.setenv("SESSION_TOKEN", "secret")
    monkeypatch.setenv("CUSTOM_BLOCKED", "secret")
    monkeypatch.setenv("LC_ALL", "C.UTF-8")

    environment = safety.build_child_environment(blocked=("custom_blocked",))

    assert environment.get("PATH") == "C:/bin"
    assert environment.get("LC_ALL") == "C.UTF-8"
    for name in (
        "OPENAI_API_KEY",
        "SOMETHING_SECRET",
        "MY_PASSWORD",
        "SERVICE_ACCESS_KEY",
        "SESSION_TOKEN",
        "CUSTOM_BLOCKED",
    ):
        assert name not in environment


def test_child_environment_drops_proxy_uris_with_userinfo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://proxy-user:proxy-password@proxy.test:8080")
    monkeypatch.setenv("ALL_PROXY", "proxy-user@proxy.test:1080")
    monkeypatch.setenv("HTTPS_PROXY", "https://proxy.test:8443")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")

    environment = safety.build_child_environment()

    assert "HTTP_PROXY" not in environment
    assert "ALL_PROXY" not in environment
    assert environment["HTTPS_PROXY"] == "https://proxy.test:8443"
    assert environment["NO_PROXY"] == "127.0.0.1,localhost"


def test_sanitize_diagnostic_text_redacts_token_shapes() -> None:
    fixture_key = "sk-" + "fixture" * 4
    raw = (
        f'Bearer abcDEF123456789 and {fixture_key} and '
        'eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl plus '
        'access_token="tok-secret-value" OPENAI_API_KEY=sk-another '
        "normal context stays"
    )

    cleaned = safety.sanitize_diagnostic_text(raw)

    assert "abcDEF123456789" not in cleaned
    assert fixture_key not in cleaned
    assert "tok-secret-value" not in cleaned
    assert "eyJhbGciOi.eyJzdWIiOi.c2lnbmF0dXJl" not in cleaned
    assert "[REDACTED]" in cleaned
    assert "normal context stays" in cleaned


def test_sanitize_metadata_redacts_values_by_sensitive_key_and_bounds_values() -> None:
    cleaned = safety.sanitize_metadata(
        {
            "api_key": "plain-value-that-does-not-look-like-a-token",
            "nested": {"refresh_token": "another-plain-value", "note": "kept"},
            "long": "x" * 50,
            "nonfinite": float("nan"),
            "input_tokens": 42,
            "session_id": "operational-id",
        },
        max_string_chars=10,
    )

    assert cleaned["api_key"] == "[REDACTED]"
    assert cleaned["nested"] == {"refresh_token": "[REDACTED]", "note": "kept"}
    assert cleaned["long"] == "x" * 10 + "..."
    assert cleaned["nonfinite"] == "[NON_FINITE]"
    assert cleaned["input_tokens"] == 42
    assert cleaned["session_id"] == "operationa..."


def test_atomic_write_replaces_a_planted_symlink_instead_of_following_it(
    tmp_path: Path,
) -> None:
    target = tmp_path / "victim.txt"
    target.write_text("original", encoding="utf-8")
    destination = tmp_path / "evidence.txt"
    try:
        os.symlink(target, destination)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable: {exc}")

    safety.atomic_write_text(destination, "evidence")

    assert destination.is_symlink() is False
    assert destination.read_text(encoding="utf-8") == "evidence"
    assert target.read_text(encoding="utf-8") == "original"


def test_atomic_write_leaves_no_temporary_files(tmp_path: Path) -> None:
    destination = tmp_path / "evidence.txt"

    safety.atomic_write_text(destination, "first")
    safety.atomic_write_text(destination, "second")

    assert destination.read_text(encoding="utf-8") == "second"
    assert [path.name for path in tmp_path.iterdir()] == ["evidence.txt"]


def test_bounded_tree_entries_enforces_the_entry_limit(tmp_path: Path) -> None:
    for index in range(5):
        (tmp_path / f"file_{index}.txt").write_text("x", encoding="utf-8")

    entries = safety.bounded_tree_entries(tmp_path, limit=10)
    assert len(entries) == 5

    with pytest.raises(ResourceLimitError):
        safety.bounded_tree_entries(tmp_path, limit=3)


def test_bounded_tree_entries_does_not_traverse_links(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "deep.txt").write_text("x", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    try:
        os.symlink(outside, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable: {exc}")

    entries = safety.bounded_tree_entries(root, limit=10)

    assert [entry.name for entry in entries] == ["link"]  # reported, never entered


def test_plain_directory_validation_rejects_a_linked_parent(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    alias = tmp_path / "alias"
    try:
        os.symlink(outside, alias, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"symlinks unavailable: {exc}")

    with pytest.raises(PathSafetyError):
        safety.ensure_plain_directory_path(alias / "child", create=True)

    assert not (outside / "child").exists()


def test_broad_workspace_roots_are_identified(tmp_path: Path) -> None:
    assert safety.is_dangerously_broad_path(Path.home()) is True
    assert safety.is_dangerously_broad_path(Path(tmp_path.anchor)) is True
    assert safety.is_dangerously_broad_path(tmp_path / "dedicated-workspace") is False


def test_file_hash_rejects_oversized_file_before_opening_it(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "large.bin"
    path.write_bytes(b"12345")
    opened = False
    original_open = Path.open

    def tracking_open(self: Path, *args: object, **kwargs: object):
        nonlocal opened
        if self == path:
            opened = True
        return original_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", tracking_open)

    with pytest.raises(ResourceLimitError):
        safety.file_sha256(path, max_bytes=4)

    assert opened is False


def test_file_evidence_size_and_hash_come_from_the_same_stable_read(
    tmp_path: Path,
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    path = root / "artifact.bin"
    content = b"stable evidence\x00\xff"
    path.write_bytes(content)

    evidence = safety.file_evidence(path, root, max_bytes=1024)

    assert evidence == {
        "path": "artifact.bin",
        "bytes": len(content),
        "sha256": sha256(content).hexdigest(),
    }


def test_stable_hash_fails_if_file_changes_during_streaming_read(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / "changing.bin"
    path.write_bytes(b"a" * (128 * 1024))
    reader_started = threading.Event()
    mutation_finished = threading.Event()
    original_open = Path.open

    class PausingReader:
        def __init__(self, handle: object) -> None:
            self.handle = handle
            self.paused = False

        def __enter__(self):
            return self

        def __exit__(self, *args: object) -> object:
            return self.handle.__exit__(*args)  # type: ignore[attr-defined]

        def fileno(self) -> int:
            return self.handle.fileno()  # type: ignore[attr-defined,no-any-return]

        def read(self, size: int = -1) -> bytes:
            if not self.paused:
                self.paused = True
                reader_started.set()
                assert mutation_finished.wait(timeout=5.0)
            return self.handle.read(size)  # type: ignore[attr-defined,no-any-return]

    def pausing_open(self: Path, *args: object, **kwargs: object):
        handle = original_open(self, *args, **kwargs)
        if self == path and args and args[0] == "rb":
            return PausingReader(handle)
        return handle

    def mutate() -> None:
        assert reader_started.wait(timeout=5.0)
        try:
            with original_open(path, "r+b") as handle:
                handle.seek(0)
                handle.write(b"b" * 1024)
                handle.flush()
                os.fsync(handle.fileno())
        finally:
            mutation_finished.set()

    monkeypatch.setattr(Path, "open", pausing_open)
    thread = threading.Thread(target=mutate, daemon=True)
    thread.start()
    try:
        with pytest.raises(PathSafetyError, match="changed"):
            safety.file_sha256(path, max_bytes=256 * 1024)
    finally:
        mutation_finished.set()
        thread.join(timeout=5.0)
    assert not thread.is_alive()


def test_hardlinked_and_missing_files_are_flagged_unsafe(tmp_path: Path) -> None:
    original = tmp_path / "original.txt"
    original.write_text("x", encoding="utf-8")
    assert safety.is_unsafe_filesystem_link(original) is False

    linked = tmp_path / "linked.txt"
    try:
        os.link(original, linked)
    except OSError as exc:
        pytest.skip(f"hardlinks unavailable: {exc}")
    assert safety.is_unsafe_filesystem_link(linked) is True
    assert safety.is_unsafe_filesystem_link(tmp_path / "missing.txt") is True
