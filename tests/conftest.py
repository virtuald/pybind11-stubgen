from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest
from snapshot_support import (
    TESTS_ROOT,
    SnapshotUpdates,
    fixture_paths,
    load_manifest,
    snapshot_impact_summary,
)

from pybind11_stubgen import CLIArgs, arg_parser, stub_parser_from_args
from pybind11_stubgen.structs import QualifiedName

_UPDATES = pytest.StashKey[SnapshotUpdates]()
_ENVIRONMENT = pytest.StashKey[dict]()


def pytest_addoption(parser):
    group = parser.getgroup("stubgen integration")
    group.addoption(
        "--integration", action="store_true", help="Run compiled demo integration tests"
    )
    group.addoption(
        "--test-environment", help="Exact environment ID from tests/environments.json"
    )
    group.addoption(
        "--update-expected",
        action="append",
        default=[],
        metavar="PROFILE",
        help="Update this explicit snapshot/diagnostic profile after all tests pass",
    )
    group.addoption(
        "--snapshot-artifacts",
        default="test-results/snapshots",
        metavar="DIR",
        help="Raw output, normalized output, stdout, stderr, and unified diffs",
    )


def pytest_configure(config):
    selected = set(config.getoption("--update-expected"))
    try:
        config.stash[_UPDATES] = SnapshotUpdates(selected)
    except ValueError as error:
        raise pytest.UsageError(str(error)) from error
    config.stash[_ENVIRONMENT] = {}
    environment_id = config.getoption("--test-environment")
    if not config.getoption("--integration"):
        if selected or environment_id:
            raise pytest.UsageError(
                "--test-environment and --update-expected require --integration"
            )
        return
    if not environment_id:
        raise pytest.UsageError("--integration requires --test-environment")
    environments = json.loads((TESTS_ROOT / "environments.json").read_text("utf-8"))
    try:
        environment = environments["environments"][environment_id]
    except KeyError as error:
        raise pytest.UsageError(
            f"Unknown test environment: {environment_id}"
        ) from error
    actual_python = f"{sys.version_info.major}.{sys.version_info.minor}"
    if actual_python != environment["python"]:
        raise pytest.UsageError(
            f"{environment_id} requires Python {environment['python']}; "
            f"this interpreter is Python {actual_python}"
        )
    allowed = set(environment["snapshot_profiles"].values()) | {
        environment_id + "-diagnostics"
    }
    if selected - allowed:
        raise pytest.UsageError(
            f"Updates do not belong to {environment_id}: {sorted(selected - allowed)}"
        )
    for profile in environment["snapshot_profiles"].values():
        fixture_paths(profile)
    config.stash[_ENVIRONMENT] = environment


def pytest_generate_tests(metafunc):
    if "snapshot_profile" in metafunc.fixturenames:
        environment = metafunc.config.stash[_ENVIRONMENT]
        profiles = list(environment.get("snapshot_profiles", {}).values())
        if "snapshot_module" in metafunc.fixturenames:
            cases = [
                (profile, module)
                for profile in profiles
                for module in sorted(fixture_paths(profile))
            ]
            metafunc.parametrize(
                ("snapshot_profile", "snapshot_module"), cases, scope="session"
            )
        else:
            metafunc.parametrize("snapshot_profile", profiles, scope="session")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--integration"):
        return
    marker = pytest.mark.skip(
        reason="requires --integration and a compiled demo fixture"
    )
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(marker)


def pytest_sessionfinish(session, exitstatus):
    updates = session.config.stash[_UPDATES]
    if not updates.selected:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if exitstatus != 0:
        if reporter:
            reporter.write_line("Tests failed: no expected files were updated.")
        return
    try:
        changed = updates.commit()
    except ValueError as error:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
        if reporter:
            reporter.write_line(f"Expected-file update aborted: {error}", red=True)
        return
    if reporter:
        reporter.write_line(f"Updated {len(changed)} expected files; nothing staged.")
        if changed:
            reporter.write_line(
                snapshot_impact_summary(
                    changed,
                    load_manifest(),
                    json.loads(
                        (TESTS_ROOT / "environments.json").read_text(encoding="utf-8")
                    ),
                )
            )


@pytest.fixture(scope="session")
def snapshot_updates(pytestconfig):
    return pytestconfig.stash[_UPDATES]


@pytest.fixture(scope="session")
def native_environment(pytestconfig, tmp_path_factory):
    environment = pytestconfig.stash[_ENVIRONMENT]
    environment_id = pytestconfig.getoption("--test-environment")
    metadata_path = os.environ.get("STUBGEN_TEST_FIXTURE_METADATA")
    if not metadata_path:
        pytest.fail(
            "Native tests require a verified fixture build. Run "
            f"`python tests/run.py --environment {environment_id}`; "
            "it supplies STUBGEN_TEST_FIXTURE_METADATA."
        )
    metadata = json.loads(Path(metadata_path).read_text("utf-8"))
    assert metadata["environment"] == environment_id
    assert metadata["python"] == environment["python"]
    assert metadata["pybind11_ref"] == environment["pybind11_ref"]
    process_environment = os.environ.copy()
    process_environment.pop("PYTHONPATH", None)
    imported = subprocess.run(
        [
            sys.executable,
            "-c",
            "import demo._bindings; print(demo._bindings.__file__)",
        ],
        cwd=tmp_path_factory.mktemp("verify-native-fixture"),
        env=process_environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert imported.returncode == 0, imported.stderr
    assert (
        Path(imported.stdout.strip()).resolve()
        == Path(metadata["fixture_module"]).resolve()
    ), "Imported demo binary differs from the recorded fixture build"
    return environment_id, environment


@pytest.fixture(scope="session")
def snapshot_artifacts(pytestconfig):
    path = Path(pytestconfig.getoption("--snapshot-artifacts"))
    if not path.is_absolute():
        path = pytestconfig.rootpath / path
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def make_module(monkeypatch):
    """Create an importable Python module and restore sys.modules after the test."""

    def make(name, source):
        module = ModuleType(name)
        monkeypatch.setitem(sys.modules, name, module)
        # Use the source's future imports, without inheriting this file's flags.
        code = compile(source, f"<{name}>", "exec", dont_inherit=True)
        exec(code, module.__dict__)
        return module

    return make


@pytest.fixture
def make_parser():
    """Construct the production parser with optional CLI flags."""

    def make(*options):
        args = arg_parser().parse_args(["example", *options], namespace=CLIArgs())
        return stub_parser_from_args(args)

    return make


@pytest.fixture
def parser(make_parser):
    """An explicit parser for low-level tests or a shared parsing session."""
    return make_parser()


@pytest.fixture
def parse_module(make_parser):
    """Parse a module in its real context, finalize, and return the ordinary IR."""

    def parse(module, *, options=()):
        parser = make_parser(*options)
        result = parser.handle_module(QualifiedName.from_str(module.__name__), module)
        parser.finalize()
        assert result is not None
        return result

    return parse
