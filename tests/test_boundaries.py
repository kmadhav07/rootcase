"""rootcase must never import shop or evals: they know the answers."""

import ast
from pathlib import Path

import pytest

ROOTCASE = Path(__file__).parents[1] / "src" / "rootcase"
FORBIDDEN = {"shop", "evals"}


def find_forbidden_imports(package, forbidden=FORBIDDEN):
    """Return 'file:line imports name' for each forbidden import in a folder."""
    problems = []
    for path in sorted(package.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [node.module]
            else:
                continue
            for name in names:
                if name.split(".")[0] in forbidden:
                    where = f"{path.relative_to(package)}:{node.lineno}"
                    problems.append(f"{where} imports {name}")
    return problems


@pytest.mark.parametrize(
    "code",
    [
        "import shop",
        "import evals",
        "import shop.db.models",
        "import shop as harmless_name",
        "import os, shop",
        "from shop import db",
        "from evals.labels import answer as a",
        "def f():\n    import shop",
        "try:\n    import evals\nexcept ImportError:\n    pass",
    ],
)
def test_forbidden_import_is_caught(tmp_path, code):
    subfolder = tmp_path / "tools"
    subfolder.mkdir()
    (subfolder / "bad.py").write_text(code)

    assert len(find_forbidden_imports(tmp_path)) == 1


@pytest.mark.parametrize(
    "code",
    [
        "import json",
        "import rootcase.replay",
        "import shopping",
        "from . import shop",
        "# import shop",
        "text = 'import shop'",
    ],
)
def test_allowed_code_is_not_flagged(tmp_path, code):
    (tmp_path / "good.py").write_text(code)

    assert find_forbidden_imports(tmp_path) == []


def test_report_says_where_the_problem_is(tmp_path):
    (tmp_path / "bad.py").write_text("import json\nfrom shop.db import orders\n")

    assert find_forbidden_imports(tmp_path) == ["bad.py:2 imports shop.db"]


def test_rootcase_respects_the_boundary():
    # Without this, a wrong path would find no files and pass by accident.
    assert (ROOTCASE / "__init__.py").exists()

    assert find_forbidden_imports(ROOTCASE) == []


@pytest.mark.parametrize("name", ["shop", "rootcase", "evals"])
def test_no_package_imports_a_throwaway_spike(name):
    spikes = {"spikes"} | {
        path.name for path in (ROOTCASE.parents[1] / "spikes").iterdir()
    }
    assert "llm_trial" in spikes

    assert find_forbidden_imports(ROOTCASE.parent / name, spikes) == []
