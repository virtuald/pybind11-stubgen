from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from snapshot_support import (
    assert_process,
    assert_raw_syntax,
    compare_diagnostics,
    compare_file_set,
    compare_module,
    diagnostic_path,
    normalize_addresses,
    normalize_stubs,
    parse_diagnostics,
    read_tree,
    render_diagnostics,
)

pytestmark = pytest.mark.integration

_MODES = {
    "annotated": "--numpy-array-wrap-with-annotated",
    "typevar": "--numpy-array-use-type-var",
}
_ACCEPTED_DEMO_ERRORS = [
    "--ignore-invalid-expressions="
    r"\(anonymous namespace\)::(Enum|Unbound)|<demo\._bindings\.flawed_bindings\..*",
    "--enum-class-locations=ConsoleForegroundColor:demo._bindings.enum",
    "--print-value-comments",
    r"--print-safe-value-reprs=Foo\(\d+\)",
]


@dataclass
class Generation:
    result: subprocess.CompletedProcess
    raw: Path
    artifacts: Path
    formatted: Path | None = None


def run_generator(work: Path, artifacts: Path, arguments: list[str]) -> Generation:
    raw = work / "raw"
    raw.mkdir()
    command = [
        sys.executable,
        "-m",
        "pybind11_stubgen",
        "demo",
        "--output-dir",
        str(raw),
        "--exit-code",
        *arguments,
    ]
    environment = os.environ.copy()
    environment.pop("PYTHONPATH", None)
    result = subprocess.run(
        command,
        cwd=work,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    # A prior run's artifacts are never inputs to this run's comparison.
    if artifacts.exists():
        shutil.rmtree(artifacts)
    artifacts.mkdir(parents=True)
    (artifacts / "command.json").write_text(json.dumps(command, indent=2) + "\n")
    (artifacts / "stdout.txt").write_text(result.stdout, encoding="utf-8")
    (artifacts / "stderr.txt").write_text(result.stderr, encoding="utf-8")
    (artifacts / "exit-status.txt").write_text(str(result.returncode) + "\n")
    shutil.copytree(raw, artifacts / "raw")
    return Generation(result, raw, artifacts)


@pytest.fixture(scope="session")
def generated_profiles():
    return {}


@pytest.fixture(scope="session")
def demo_generation(
    snapshot_profile,
    native_environment,
    snapshot_artifacts,
    tmp_path_factory,
    generated_profiles,
):
    if snapshot_profile in generated_profiles:
        return generated_profiles[snapshot_profile]
    _, environment = native_environment
    mode = next(
        mode
        for mode, profile in environment["snapshot_profiles"].items()
        if profile == snapshot_profile
    )
    generation = run_generator(
        tmp_path_factory.mktemp(snapshot_profile),
        snapshot_artifacts / snapshot_profile,
        [_MODES[mode], *_ACCEPTED_DEMO_ERRORS],
    )
    generated_profiles[snapshot_profile] = generation
    return generation


@pytest.fixture(scope="session")
def formatted_demo(demo_generation, native_environment):
    # These prerequisites run even when `-k` selects just one module snapshot.
    assert_process(demo_generation.result, returncode=0, stderr="")
    if demo_generation.formatted is None:
        formatted = demo_generation.artifacts / "formatted"
        normalize_stubs(
            demo_generation.raw, formatted, python=native_environment[1]["python"]
        )
        demo_generation.formatted = formatted
    return demo_generation.formatted


def test_demo_generation_succeeds(demo_generation):
    assert_process(demo_generation.result, returncode=0, stderr="")


def test_demo_raw_output_is_python(demo_generation):
    assert_raw_syntax(demo_generation.raw)


def test_demo_expected_file_set(snapshot_profile, demo_generation, formatted_demo):
    compare_file_set(snapshot_profile, formatted_demo, demo_generation.artifacts)


def test_demo_module_output(
    snapshot_profile,
    snapshot_module,
    demo_generation,
    formatted_demo,
    snapshot_updates,
):
    compare_module(
        snapshot_profile,
        snapshot_module,
        formatted_demo,
        demo_generation.artifacts,
        snapshot_updates,
    )


@pytest.fixture(scope="session")
def demo_errors(native_environment, snapshot_artifacts, tmp_path_factory):
    environment_id, _ = native_environment
    case = environment_id + "-diagnostics"
    return run_generator(tmp_path_factory.mktemp(case), snapshot_artifacts / case, [])


def test_demo_errors_exit_status(demo_errors):
    assert_process(demo_errors.result, returncode=1)
    assert read_tree(demo_errors.raw) == {}, (
        "Errors with --exit-code must prevent writes"
    )


def test_demo_diagnostics(native_environment, demo_errors, snapshot_updates):
    # A focused diagnostic update must still validate all process contracts.
    assert_process(demo_errors.result, returncode=1)
    assert read_tree(demo_errors.raw) == {}, (
        "Errors with --exit-code must prevent writes"
    )
    stderr = normalize_addresses(demo_errors.result.stderr)
    assert render_diagnostics(parse_diagnostics(stderr)) == stderr
    environment_id, environment = native_environment
    reference_profile = environment["snapshot_profiles"]["annotated"]
    compare_diagnostics(
        environment_id + "-diagnostics",
        demo_errors.result.stderr,
        diagnostic_path(reference_profile),
        demo_errors.artifacts,
        snapshot_updates,
    )


def test_demo_diagnostic_formatting(demo_errors):
    # Record order is deliberately unspecified; the raw rendering of each
    # record, including alignment/newlines and multiline messages, is checked.
    stderr = normalize_addresses(demo_errors.result.stderr)
    assert render_diagnostics(parse_diagnostics(stderr)) == stderr
