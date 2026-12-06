"""AST zero-bloat purity check for Layer 0 (src/clinic_atlas/contracts/)."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

_STDLIB_DYNAMIC_LOADERS: frozenset[str] = frozenset(
    {"importlib", "runpy", "pydoc", "pkgutil", "zipimport"}
)
_ALLOWED_ROOTS: frozenset[str] = frozenset(
    (set(sys.stdlib_module_names) - _STDLIB_DYNAMIC_LOADERS) | {"pydantic", "clinic_atlas"}
)
_FORBIDDEN_ROOTS: frozenset[str] = (
    frozenset(
        {
            "duckdb",
            "fastapi",
            "geopandas",
            "httpx",
            "pandas",
            "polars",
            "pyproj",
            "requests",
            "shapely",
            "urllib3",
        }
    )
    | _STDLIB_DYNAMIC_LOADERS
)
_DYNAMIC_EXEC_NAMES: frozenset[str] = frozenset(
    {"__import__", "import_module", "exec", "eval", "compile"}
)
_DYNAMIC_IMPORT_LITERALS: frozenset[str] = frozenset({"__import__", "import_module"})


def _contracts_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "src" / "clinic_atlas" / "contracts"


def _is_re_compile_attr(node: ast.Attribute) -> bool:
    return node.attr == "compile" and isinstance(node.value, ast.Name) and node.value.id == "re"


def find_layer0_purity_violations(source: str, filename: str = "<snippet>") -> list[str]:
    """Inspect AST of a Layer 0 source string and return any dependency-fence violations."""
    tree = ast.parse(source, filename=filename)
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root in _FORBIDDEN_ROOTS:
                    violations.append(f"Forbidden import {alias.name} in {filename}")
                elif root not in _ALLOWED_ROOTS:
                    violations.append(f"Non-Layer0 import {alias.name} in {filename}")
                elif root == "clinic_atlas" and not alias.name.startswith("clinic_atlas.contracts"):
                    violations.append(f"Cross-layer import {alias.name} in {filename}")
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                violations.append(
                    f"Relative import (level={node.level}, module={node.module!r}) "
                    f"forbidden in {filename}"
                )
                continue
            if node.module is None:
                violations.append(f"ImportFrom without module in {filename}")
                continue
            root = node.module.split(".", 1)[0]
            if root in _FORBIDDEN_ROOTS:
                violations.append(f"Forbidden import {node.module} in {filename}")
            elif root not in _ALLOWED_ROOTS:
                violations.append(f"Non-Layer0 import {node.module} in {filename}")
            elif root == "clinic_atlas" and not node.module.startswith("clinic_atlas.contracts"):
                violations.append(f"Cross-layer import {node.module} in {filename}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _DYNAMIC_EXEC_NAMES:
                violations.append(f"Dynamic exec/import call {node.func.id}() in {filename}")
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr in _DYNAMIC_EXEC_NAMES
                and not _is_re_compile_attr(node.func)
            ):
                violations.append(f"Dynamic exec/import call .{node.func.attr}() in {filename}")
        elif (
            isinstance(node, ast.Attribute)
            and node.attr in _DYNAMIC_EXEC_NAMES
            and not _is_re_compile_attr(node)
        ):
            violations.append(f"Dynamic exec/import attribute .{node.attr} in {filename}")
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in _DYNAMIC_IMPORT_LITERALS
        ):
            violations.append(f"Dynamic import string literal {node.value!r} in {filename}")

    return violations


def test_layer0_contracts_import_only_stdlib_and_pydantic() -> None:
    """Verify Layer 0 imports strictly stdlib (ex-loaders) + pydantic + clinic_atlas.contracts."""
    contracts_dir = _contracts_dir()
    py_files = sorted(contracts_dir.rglob("*.py"))
    assert py_files, "Expected Python modules in src/clinic_atlas/contracts/"

    all_violations: list[str] = []
    for py_file in py_files:
        all_violations.extend(
            find_layer0_purity_violations(
                py_file.read_text(encoding="utf-8"),
                filename=str(py_file),
            )
        )
    assert not all_violations, "\n".join(all_violations)


@pytest.mark.parametrize(
    "hostile_snippet",
    [
        "from ..spatial import x\n",
        "from .. import gates\n",
        'import importlib\nimportlib.import_module("duckdb")\n',
        '__import__("clinic_atlas.gates.g1")\n',
        'getattr(__builtins__, "__import__")("duckdb")\n',
        'exec("import duckdb")\n',
        "eval(\"__import__('duckdb')\")\n",
        'compile("import duckdb", "<x>", "exec")\n',
        'import runpy\nrunpy.run_module("duckdb")\n',
        'import pydoc\npydoc.locate("duckdb.connect")\n',
        "import pkgutil\n",
        "import zipimport\n",
    ],
)
def test_layer0_purity_scanner_catches_hostile_import_bypasses(hostile_snippet: str) -> None:
    """Verify AST purity helper rejects relative escapes, loaders, and exec/eval/compile."""
    violations = find_layer0_purity_violations(hostile_snippet)
    assert violations, f"Expected violation for hostile snippet: {hostile_snippet!r}"
