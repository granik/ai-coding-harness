"""Compile the copied application without relying on third-party packages."""

from __future__ import annotations

import os
from pathlib import Path
import py_compile

root = Path(os.environ["HARNESS_REPO"]).resolve()
files = sorted(root.glob("*.py"))
for path in files:
    py_compile.compile(str(path), doraise=True, cfile=str(Path(os.environ.get("TMPDIR", "/tmp")) / (path.stem + ".pyc")))
print(f"build: compiled {len(files)} Python modules")
