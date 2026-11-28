"""Run the actual CLI against tiny Python fixtures, including failure cases."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

import pybind11_stubgen


@pytest.fixture
def cli(tmp_path):
    module_dir = tmp_path / "modules"
    module_dir.mkdir()
    output_dir = tmp_path / "output"
    # Subprocesses must exercise the same source install or built wheel that
    # pytest imported, rather than always picking up the checkout.
    import_root = Path(pybind11_stubgen.__file__).resolve().parent.parent

    def run(modules, options=()):
        for name, source in modules.items():
            (module_dir / f"{name}.py").write_text(source, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONPATH"] = os.pathsep.join([str(import_root), str(module_dir)])
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "pybind11_stubgen",
                *modules,
                "-o",
                str(output_dir),
                *options,
            ],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        return result, output_dir

    return run


def test_dry_run_writes_no_output(cli):
    result, output = cli({"example": "def f(x: int) -> int: pass"}, ["--dry-run"])

    assert result.returncode == 0, result.stderr
    assert not output.exists()


@pytest.mark.parametrize("dry_run", [False, True], ids=["generate", "dry-run"])
def test_exit_code_reports_errors_before_creating_output(cli, dry_run):
    options = ["--exit-code", *(["--dry-run"] if dry_run else [])]
    result, output = cli({"example": 'def f(x: "Missing") -> int: pass'}, options)

    assert result.returncode == 1
    assert "In example.f" in result.stderr
    assert "Missing" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize(
    ("pattern", "success"),
    [("^Missing$", True), ("^SomethingElse$", False)],
    ids=["matching-name", "unmatched-name"],
)
def test_ignore_unresolved_names_suppresses_only_matching_errors(cli, pattern, success):
    result, output = cli(
        {"example": 'def f(x: "Missing") -> int: pass'},
        ["--exit-code", "--ignore-unresolved-names", pattern],
    )

    assert result.returncode == (0 if success else 1), result.stderr
    assert (output / "example.pyi").exists() is success
    assert ("Can't find/import 'Missing'" in result.stderr) is not success


def test_ignoring_a_name_does_not_suppress_invalid_identifiers(cli):
    result, output = cli(
        {
            "example": 'def f(x: "Missing"): pass\nglobals()["bad-name"] = 1\n',
        },
        ["--exit-code", "--ignore-unresolved-names", "^Missing$"],
    )

    assert result.returncode == 1
    assert "Invalid identifier 'bad-name'" in result.stderr
    assert "Can't find/import 'Missing'" not in result.stderr
    assert not output.exists()


def test_multiple_modules_share_no_annotation_imports(cli):
    result, output = cli(
        {
            "first": 'def f(x: "datetime.date") -> "datetime.date": pass',
            "second": "def g(x: int) -> int: pass",
        },
        ["--exit-code"],
    )

    assert result.returncode == 0, result.stderr
    assert {path.name for path in output.iterdir()} == {"first.pyi", "second.pyi"}
    assert "import datetime" in (output / "first.pyi").read_text()
    assert "datetime" not in (output / "second.pyi").read_text()


def test_error_in_later_module_prevents_all_output(cli):
    result, output = cli(
        {"first": "def f(): pass", "second": 'def g(x: "Missing"): pass'},
        ["--exit-code"],
    )

    assert result.returncode == 1
    assert "In second.g" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("--numpy-array-wrap-with-annotated", "--numpy-array-use-type-var"),
        ("--numpy-array-wrap-with-annotated", "--numpy-array-remove-parameters"),
        ("--numpy-array-use-type-var", "--numpy-array-remove-parameters"),
    ],
)
def test_numpy_modes_are_mutually_exclusive(cli, first, second):
    result, output = cli({"example": "value = 1"}, [first, second])

    assert result.returncode == 2
    assert "not allowed with argument" in result.stderr
    assert not output.exists()


def test_root_suffix_and_python_extension_are_applied_by_cli(cli):
    result, output = cli(
        {"example": "def f(x: int) -> int: pass"},
        ["--root-suffix=-stubs", "--stub-extension", "py", "--exit-code"],
    )

    assert result.returncode == 0, result.stderr
    assert {
        p.relative_to(output).as_posix() for p in output.rglob("*") if p.is_file()
    } == {"example-stubs/__init__.py"}
