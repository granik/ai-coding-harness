"""Trusted, explicit project configuration registry."""

from __future__ import annotations

from pathlib import Path
import tomllib

from .config import ConfigError, HarnessConfig, load_config


class ProjectRegistry:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        try:
            data = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as error:
            raise ConfigError(f"Cannot load project registry {self.path}: {error}") from error
        entries = data.get("projects")
        if not isinstance(entries, list) or not entries:
            raise ConfigError("registry must contain at least one [[projects]] entry")
        self.projects: dict[str, Path] = {}
        for item in entries:
            if not isinstance(item, dict) or set(item) != {"id", "config"}:
                raise ConfigError("Each registry entry needs exactly id and config")
            project_id, raw = item["id"], item["config"]
            if not isinstance(project_id, str) or not project_id.strip():
                raise ConfigError("Project id must be a non-empty string")
            if project_id in self.projects:
                raise ConfigError(f"Duplicate project id: {project_id}")
            if not isinstance(raw, str) or not raw:
                raise ConfigError(f"Project {project_id}: config must be a path")
            lexical = self.path.parent / raw
            if any(part.is_symlink() for part in [lexical, *lexical.parents] if part.exists()):
                raise ConfigError(f"Project {project_id}: symlink config paths are not allowed")
            config = lexical.resolve()
            if not config.is_relative_to(self.path.parent):
                raise ConfigError(f"Project {project_id}: config path escapes registry directory")
            if config.is_symlink() or not config.is_file():
                raise ConfigError(f"Project {project_id}: config does not exist as a regular file")
            self.projects[project_id] = config

    def list(self) -> list[tuple[str, HarnessConfig]]:
        return [(name, load_config(path)) for name, path in sorted(self.projects.items())]

    def select(self, project_id: str) -> HarnessConfig:
        try:
            path = self.projects[project_id]
        except KeyError as error:
            raise ConfigError(f"Project is not allowed by the registry: {project_id}") from error
        return load_config(path)
