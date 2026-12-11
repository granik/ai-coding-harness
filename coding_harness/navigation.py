"""Static repository navigation without executing repository code."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess

from .workspace import DisposableWorkspace, WorkspaceError


class RepositoryNavigator:
    def __init__(self, workspace: DisposableWorkspace, *, max_items: int = 300) -> None:
        self.workspace = workspace
        self.max_items = max_items

    def git_state(self) -> dict:
        """Report Git state for the immutable source and disposable copy."""
        source = self.workspace.source
        repo = self.workspace.repo
        def state(root: Path) -> dict:
            if not (root / ".git").exists():
                return {"available": False, "reason": "not a Git checkout"}
            def git(*args: str) -> str:
                result = subprocess.run(
                    ["git", "-C", str(root), *args], capture_output=True,
                    text=True, timeout=5, check=False,
                )
                if result.returncode:
                    raise WorkspaceError(result.stderr.strip() or "Git query failed")
                return result.stdout.strip()
            return {
                "available": True,
                "head": git("rev-parse", "HEAD"),
                "branch": git("branch", "--show-current"),
                "status": git("status", "--porcelain"),
            }
        source_state = state(source)
        return {
            "source": source_state,
            "working_copy": {
                "available": True,
                "git_metadata_copied": False,
                "baseline_head": source_state.get("head"),
                "changed_files": self.workspace.changed_files(),
            },
        }

    def symbols(self, path: str | None = None) -> dict:
        files = [path] if path else self.workspace.list_files()
        items = []
        for relative in files:
            target = self.workspace.resolve(relative, must_exist=True)
            if target.suffix != ".py" or target.stat().st_size > self.workspace.max_file_bytes:
                continue
            try:
                tree = ast.parse(target.read_text(encoding="utf-8"), filename=relative)
            except (OSError, UnicodeError, SyntaxError):
                continue
            module = Path(relative).with_suffix("").as_posix().replace("/", ".")
            items.append({"kind": "module", "name": module, "path": relative, "line": 1})
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    items.append({"kind": "class", "name": node.name, "path": relative, "line": node.lineno})
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            items.append({"kind": "method", "name": f"{node.name}.{child.name}",
                                          "path": relative, "line": child.lineno})
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    items.append({"kind": "function", "name": node.name, "path": relative, "line": node.lineno})
            if len(items) >= self.max_items:
                break
        return {"symbols": items[:self.max_items], "truncated": len(items) > self.max_items}

    @staticmethod
    def _imports(tree: ast.Module) -> list[str]:
        result = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                result.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                prefix = "." * node.level + (node.module or "")
                if node.module is None:
                    result.extend(prefix + alias.name for alias in node.names)
                else:
                    result.append(prefix)
                    result.extend(prefix + "." + alias.name for alias in node.names if alias.name != "*")
        return sorted(set(result))

    def dependencies(self, path: str) -> dict:
        target = self.workspace.resolve(path, must_exist=True)
        if target.suffix != ".py":
            raise WorkspaceError("Dependency navigation requires a Python file")
        if target.stat().st_size > self.workspace.max_file_bytes:
            raise WorkspaceError("File exceeds the configured navigation limit")
        tree = ast.parse(target.read_text(encoding="utf-8"), filename=path)
        imports = self._imports(tree)
        importers = []
        module = target.stem
        for relative in self.workspace.list_files():
            candidate = self.workspace.resolve(relative, must_exist=True)
            if (candidate.suffix != ".py" or relative == path
                    or candidate.stat().st_size > self.workspace.max_file_bytes):
                continue
            try:
                other = ast.parse(candidate.read_text(encoding="utf-8"), filename=relative)
            except (OSError, UnicodeError, SyntaxError):
                continue
            module_path = Path(relative).with_suffix("").as_posix().replace("/", ".")
            import_names = {name.lstrip(".") for name in self._imports(other)}
            if any(name == module or name.endswith("." + module)
                   or name == module_path or name.endswith("." + module_path)
                   for name in import_names):
                importers.append(relative)
        return {"path": path, "imports": imports, "imported_by": importers[:self.max_items],
                "truncated": len(importers) > self.max_items}

    def map(self) -> dict:
        modules = []
        for relative in self.workspace.list_files():
            target = self.workspace.resolve(relative, must_exist=True)
            if target.suffix != ".py" or target.stat().st_size > self.workspace.max_file_bytes:
                continue
            try:
                tree = ast.parse(target.read_text(encoding="utf-8"), filename=relative)
            except (OSError, UnicodeError, SyntaxError):
                continue
            modules.append({"path": relative, "imports": self._imports(tree)})
            if len(modules) >= self.max_items:
                break
        return {
            "git": self.git_state(), "symbols": self.symbols(),
            "module_imports": modules, "file_count": len(self.workspace.list_files()),
            "modules_truncated": len(modules) >= self.max_items,
        }
