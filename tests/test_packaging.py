import configparser
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path


def _build_source_wheel(tmp_path):
    root = Path(__file__).resolve().parents[1]
    source = tmp_path / "source"
    source.mkdir()
    for name in ("pyproject.toml", "README.md", "LICENSE"):
        shutil.copy2(root / name, source / name)
    for name in ("pybind11_stubgen", "tests"):
        shutil.copytree(
            root / name,
            source / name,
            ignore=shutil.ignore_patterns(
                "__pycache__", "build", "*.egg-info", ".ruff_cache"
            ),
        )

    output = tmp_path / "dist"
    command = ["uv", "build", "--wheel", "--offline", "--no-build-isolation"]
    command += ["--python", sys.executable, "--out-dir", str(output), str(source)]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr
    (wheel,) = output.glob("*.whl")
    return wheel


def test_wheel_contains_package_and_entry_point_but_no_tests(tmp_path):
    selected_wheel = os.environ.get("STUBGEN_TEST_WHEEL")
    wheel = Path(selected_wheel) if selected_wheel else _build_source_wheel(tmp_path)
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "pybind11_stubgen/__init__.py" in names
        assert "pybind11_stubgen/py.typed" in names
        assert not [name for name in names if name.startswith("tests/")]
        (entry_points,) = [
            name for name in names if name.endswith(".dist-info/entry_points.txt")
        ]
        metadata = configparser.ConfigParser()
        metadata.read_string(archive.read(entry_points).decode())
        assert metadata["console_scripts"]["pybind11-stubgen"] == (
            "pybind11_stubgen.__init__:main"
        )
