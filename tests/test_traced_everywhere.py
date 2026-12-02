"""File: tests/test_traced_everywhere.py

Enforces Juan's rule (D-17): every function and method under app/ and scripts/ is decorated with
@traced(...), so it logs its file, name and what it does. Lambdas are exempt.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _is_traced(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """True when one of the decorators is traced(...)."""
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Name) and target.id == "traced":
            return True
    return False


def test_every_function_is_traced() -> None:
    """Fail listing every function without @traced (except inside the tracer itself)."""
    missing = []
    for path in sorted([*ROOT.joinpath("app").rglob("*.py"), *ROOT.joinpath("scripts").rglob("*.py")]):
        rel = path.relative_to(ROOT).as_posix()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not _is_traced(node):
                if rel == "app/core/logging.py":
                    continue  # the tracer cannot trace itself
                missing.append(f"{rel}:{node.lineno} {node.name}")
    assert not missing, "functions without @traced:\n" + "\n".join(missing)
