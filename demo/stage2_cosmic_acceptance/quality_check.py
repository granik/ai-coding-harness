"""Static syntax and unreachable-tail quality check for the disposable code."""

from __future__ import annotations

import ast
import os
from pathlib import Path

root = Path(os.environ["HARNESS_REPO"]).resolve()
problems = []

for path in sorted(root.glob("*.py")):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, UnicodeError, SyntaxError) as error:
        problems.append(f"{path.name}: {error}")
        continue
    for node in ast.walk(tree):
        for field in ("body", "orelse", "finalbody"):
            body = getattr(node, field, None)
            if not isinstance(body, list):
                continue
            ended = False
            for statement in body:
                if ended:
                    problems.append(f"{path.name}:{statement.lineno}: unreachable code")
                    break
                ended = isinstance(statement, (ast.Return, ast.Raise, ast.Break, ast.Continue))

if problems:
    raise SystemExit("\n".join(problems))
print("quality: application Python files parse and contain no obvious unreachable code")
