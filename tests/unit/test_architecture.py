"""Enforces the layering rule: core/ must not depend on any outer layer."""

import ast
import sys
from pathlib import Path

import docuforge.core

# An allowlist, so a new library is refused until someone decides it belongs in core.
ALLOWED_PACKAGES = sys.stdlib_module_names | {"pydantic"}
CORE_PACKAGE = "docuforge.core"


def find_forbidden_imports(source: str) -> list[str]:
    """Return every import in `source` that core/ is not allowed to use."""
    forbidden: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            # Relative imports could climb out of core/, so only absolute ones are allowed.
            names = ["." * node.level + (node.module or "")]
        else:
            continue
        forbidden += [name for name in names if not _is_allowed(name)]
    return forbidden


def _is_allowed(name: str) -> bool:
    in_core = name == CORE_PACKAGE or name.startswith(CORE_PACKAGE + ".")
    return in_core or name.split(".")[0] in ALLOWED_PACKAGES


def test_core_has_no_forbidden_imports() -> None:
    core_files = list(Path(docuforge.core.__path__[0]).rglob("*.py"))
    assert core_files, "no core files found, so this test would check nothing"

    problems = {
        path.name: forbidden
        for path in core_files
        if (forbidden := find_forbidden_imports(path.read_text(encoding="utf-8")))
    }

    assert problems == {}


def test_checker_reports_forbidden_imports() -> None:
    source = (
        "import fastapi\n"
        "from sqlalchemy.orm import Session\n"
        "from docuforge.parsers import docx\n"
        "from ..parsers import html\n"
    )

    assert find_forbidden_imports(source) == [
        "fastapi",
        "sqlalchemy.orm",
        "docuforge.parsers",
        "..parsers",
    ]


def test_checker_accepts_allowed_imports() -> None:
    source = "import re\nfrom pydantic import BaseModel\nfrom docuforge.core.ir import Block\n"

    assert find_forbidden_imports(source) == []
