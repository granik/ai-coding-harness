"""Atomic session manifests, integrity checks, and single-resumer locking."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
import uuid


SESSION_VERSION = 1


class SessionError(RuntimeError):
    pass


def tree_fingerprint(root: Path) -> str:
    digest = hashlib.sha256()
    if not root.is_dir():
        raise SessionError(f"Workspace directory is missing: {root}")
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        if path.is_symlink():
            raise SessionError(f"Workspace contains a symlink: {path}")
        relative = path.relative_to(root).as_posix()
        digest.update(relative.encode("utf-8"))
        digest.update(b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


class SessionStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, session_id: str) -> Path:
        if not session_id or any(ch not in "0123456789abcdef-" for ch in session_id.lower()):
            raise SessionError("Invalid session id")
        path = (self.root / f"{session_id}.json").resolve()
        if not path.is_relative_to(self.root):
            raise SessionError("Session path escaped the session store")
        return path

    def save(self, data: dict) -> None:
        target = self.path(data["session_id"])
        payload = dict(data)
        payload["schema_version"] = SESSION_VERSION
        payload["updated_at"] = time.time()
        fd, tmp_name = tempfile.mkstemp(prefix=".session-", dir=self.root)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, target)
            directory_fd = os.open(self.root, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)

    def load(self, session_id: str) -> dict:
        try:
            data = json.loads(self.path(session_id).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise SessionError(f"Cannot load session {session_id}: {error}") from error
        if data.get("schema_version") != SESSION_VERSION:
            raise SessionError("Unsupported session schema version")
        if data.get("session_id") != session_id:
            raise SessionError("Session ID mismatch")
        return data

    def create_id(self) -> str:
        return uuid.uuid4().hex

    @staticmethod
    def config_fingerprint(config) -> str:
        value = {
            "config_path": str(config.path),
            "project": {
                "name": config.project.name, "source": str(config.project.source),
                "runs_dir": str(config.project.runs_dir),
                "start_commit": config.project.start_commit, "task": config.project.task,
                "writable": list(config.project.writable), "mode": config.project.mode,
                "acceptance_criteria": list(config.project.acceptance_criteria),
                "acceptance_dir": str(config.project.acceptance_dir) if config.project.acceptance_dir else None,
            },
            "model": {"name": config.model.name, "endpoint": config.model.endpoint,
                      "timeout_seconds": config.model.timeout_seconds,
                      "context_tokens": config.model.context_tokens,
                      "predict_tokens": config.model.predict_tokens},
            "limits": vars(config.limits),
            "execution": vars(config.execution),
            "checks": [{"name": c.name, "command": list(c.command), "cwd": c.cwd,
                        "kind": c.kind, "model_allowed": c.model_allowed,
                        "timeout_seconds": c.timeout_seconds} for c in config.checks],
        }
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    @contextmanager
    def lock(self, session_id: str):
        lock_path = self.path(session_id).with_suffix(".lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise SessionError(f"Session {session_id} is already active") from error
            yield
        finally:
            os.close(fd)

    def verify_workspace(self, data: dict, session_store: Path) -> Path:
        workspace = Path(data.get("workspace", "")).resolve()
        allowed = session_store.resolve()
        if not workspace.is_relative_to(allowed):
            raise SessionError("Saved workspace is outside the configured runs directory")
        actual = tree_fingerprint(workspace)
        if actual != data.get("workspace_fingerprint"):
            raise SessionError("Workspace fingerprint mismatch; session paused")
        return workspace
