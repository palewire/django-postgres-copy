"""Quality limits may get stricter, never looser.

When you improve a number, update it here too. Loosening one means editing this
file, so the change shows up in review.
"""

import pathlib
import re
import tomllib

ROOT = pathlib.Path(__file__).resolve().parent.parent
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text())
# Escape hatches from type checking in the library today.
CASTS = 21
ANYS = 3
RECIPE = [
    "\t$(MAKE) install-test DRIVER=psycopg",
    "\t$(RUN) pytest --cov=postgres_copy --cov-branch --cov-report= --cov-fail-under=0",
    "\t$(MAKE) install-test DRIVER=psycopg2",
    "\t$(RUN) pytest --cov=postgres_copy --cov-branch --cov-append --cov-report= --cov-fail-under=0",
    "\t$(RUN) coverage report",
]
SOURCE = "".join(p.read_text() for p in sorted((ROOT / "postgres_copy").rglob("*.py")))


# The exact tool settings. A change to pyproject.toml must be repeated here.
EXPECTED = {
    "ruff": {
        "target-version": "py311",
        "preview": True,
        "lint": {
            "explicit-preview-rules": True,
            "select": [
                "E",
                "F",
                "B",
                "C4",
                "DTZ",
                "G",
                "LOG",
                "W",
                "I",
                "UP",
                "N",
                "ANN",
                "YTT",
                "S",
                "BLE",
                "FA",
                "ICN",
                "PIE",
                "Q",
                "RSE",
                "RET",
                "SLOT",
                "SIM",
                "TID",
                "PTH",
                "PT",
                "TC",
                "FLY",
                "PERF",
                "RUF",
                "D",
                "DOC201",
                "DOC402",
                "DOC403",
                "DOC501",
                "DOC502",
                "ASYNC",
                "C90",
                "ERA",
                "EXE",
                "FIX",
                "FURB",
                "INT",
                "ISC",
                "PGH",
                "PL",
                "PYI",
                "T10",
            ],
            "ignore": [
                "E501",
                "UP046",
                "S101",
                "SIM103",
                "SIM108",
                "SIM117",
                "PERF401",
                "RUF001",
                "RUF005",
            ],
            "mccabe": {"max-complexity": 10},
            "pylint": {
                "max-args": 13,
                "max-positional-args": 13,
                "max-branches": 12,
                "max-returns": 6,
                "max-statements": 50,
            },
            "pydocstyle": {"convention": "google"},
            "per-file-ignores": {
                "scripts/worktree_prune.py": ["C901", "PLR0911", "PLR0912"],
                "scripts/check_suppression_inventory.py": ["PLW2901"],
                "tests/*": [
                    "D",
                    "DOC",
                    "ANN",
                    "PLR2004",
                    "S105",
                    "S108",
                    "C408",
                    "G004",
                    "PT009",
                    "PT019",
                    "PT027",
                    "PTH118",
                    "PTH120",
                    "S608",
                    "SIM115",
                    "UP031",
                    "SIM118",
                ],
            },
        },
        "format": {"docstring-code-format": True},
    },
    "ty": {
        "environment": {"python-version": "3.11"},
        "analysis": {"allowed-unresolved-imports": ["psycopg"]},
        "src": {
            "include": ["postgres_copy"],
            "exclude": [
                "tests/**",
                "build/**",
                ".venv/**",
                ".github/**",
                ".vscode/**",
                "**/__pycache__",
            ],
        },
        "rules": {"all": "error", "missing-override-decorator": "ignore"},
    },
    "coverage": {
        "run": {
            "branch": True,
            "relative_files": True,
            "source": ["postgres_copy"],
            "omit": ["*/__pycache__/*"],
        },
        "report": {"fail_under": 100, "show_missing": True, "skip_covered": True},
    },
}


def test_tool_settings_are_unchanged():
    assert {name: CONFIG["tool"][name] for name in EXPECTED} == EXPECTED


def test_no_other_config_file_overrides_them():
    names = ["ruff.toml", ".ruff.toml", "ty.toml", ".coveragerc", "setup.cfg"]
    names += ["tox.ini", "pytest.ini", ".pytest.ini"]
    found = [
        path.name
        for name in names
        for path in ROOT.rglob(name)
        if ".venv" not in path.parts
    ]
    assert found == []
    nested = [
        path
        for path in ROOT.rglob("pyproject.toml")
        if ".venv" not in path.parts and path.parent != ROOT
    ]
    assert nested == []


def test_coverage_is_enforced_in_ci():
    makefile = (ROOT / "Makefile").read_text()
    recipe = makefile.split("\ncoverage-all:", 1)[1].split("\n\n", 1)[0]
    assert recipe.splitlines()[1:] == RECIPE
    workflow = (ROOT / ".github/workflows/continuous-deployment.yaml").read_text()
    job = workflow.split("\n  coverage:\n", 1)[1].split("\n  test-python:", 1)[0]
    assert "run: make coverage-all\n" in job
    assert job.count("\n    env:\n") == 1
    assert job.count("image: postgres:") == 1
    assert "if:" not in job
    assert "continue-on-error" not in job
    assert "needs: [check, coverage, postgis, test-python, docs, build]" in workflow


def test_no_source_opts_out_of_checks():
    assert "pragma: no " not in SOURCE
    assert "no_type_check" not in SOURCE


def test_type_escape_hatches_do_not_grow():
    assert len(re.findall(r"\bcast\(", SOURCE)) == CASTS
    assert len(re.findall(r"\bAny\b", SOURCE)) == ANYS
