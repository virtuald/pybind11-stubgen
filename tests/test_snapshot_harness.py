from __future__ import annotations

import json
import subprocess

import pytest

from snapshot_support import (
    EXPECTED_ROOT,
    TESTS_ROOT,
    SnapshotUpdates,
    assert_process,
    compare_diagnostics,
    compare_module,
    compare_snapshot,
    diagnostic_path,
    fixture_paths,
    load_manifest,
    normalize_addresses,
    normalize_stubs,
    parse_diagnostics,
    read_tree,
    render_diagnostics,
    snapshot_impact_summary,
)


@pytest.fixture(autouse=True)
def local_update_environment(monkeypatch):
    # The update-policy unit tests model a local developer run; the dedicated
    # CI-policy test below explicitly restores CI=true and checks rejection.
    monkeypatch.delenv("CI", raising=False)


@pytest.fixture
def example(tmp_path):
    expected = tmp_path / "expected"
    expected.mkdir()
    (expected / "module.pyi").write_text("value: int\n")
    manifest = {
        "schema_version": 1,
        "common": {"demo.pyi": "module.pyi"},
        "profiles": {"first": {"files": {}}, "second": {"files": {}}},
    }
    (expected / "manifest.json").write_text(json.dumps(manifest))
    actual = tmp_path / "actual"
    actual.mkdir()
    (actual / "demo.pyi").write_text("value: int\n")
    return expected, actual, tmp_path / "artifacts"


@pytest.mark.parametrize("change", ["missing", "extra", "content"])
def test_snapshot_rejects_file_and_content_regressions(example, change):
    expected, actual, artifacts = example
    if change == "missing":
        (actual / "demo.pyi").unlink()
    elif change == "extra":
        (actual / "unexpected.pyi").write_text("unexpected: str\n")
    else:
        (actual / "demo.pyi").write_text("value: str\n")
    with pytest.raises(AssertionError):
        compare_snapshot(
            "first", actual, artifacts, SnapshotUpdates(set()), expected_root=expected
        )
    diff = (artifacts / "stubs.diff").read_text()
    assert diff
    if change == "content":
        assert "-value: int" in diff and "+value: str" in diff


def test_working_expectations_are_authoritative(example):
    expected, actual, artifacts = example
    # An intentional, uncommitted edit is the reference; no Git HEAD/index needed.
    (expected / "module.pyi").write_text("value: str\n")
    (actual / "demo.pyi").write_text("value: str\n")
    compare_snapshot(
        "first", actual, artifacts, SnapshotUpdates(set()), expected_root=expected
    )


def test_fixture_resolution_does_not_depend_on_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    paths = fixture_paths("py312-pb30-annotated")
    assert paths
    assert all(path.is_relative_to(EXPECTED_ROOT) for path in paths.values())


def test_unknown_profile_does_not_fall_back():
    with pytest.raises(ValueError, match="Unknown snapshot profile"):
        fixture_paths("py999-pb999-annotated")


def test_manifest_covers_declared_profiles_and_has_no_orphaned_stubs():
    environments = json.loads((TESTS_ROOT / "environments.json").read_text())
    declared = {
        profile
        for environment in environments["environments"].values()
        for profile in environment["snapshot_profiles"].values()
    }
    manifest = load_manifest()
    assert set(manifest["profiles"]) == declared
    referenced = set()
    for profile in declared:
        referenced.update(fixture_paths(profile).values())
        assert diagnostic_path(profile).is_file()
    assert referenced == set((EXPECTED_ROOT / "stubs").rglob("*.pyi"))


@pytest.fixture
def impact_manifests():
    # Several profiles consume one file, and two modes share one native build.
    manifest = {
        "schema_version": 1,
        "common": {"demo/common.pyi": "stubs/common.pyi"},
        "profiles": {
            "a-annotated": {
                "files": {"demo/shared.pyi": "stubs/shared.pyi"},
                "diagnostics": "diagnostics/shared.txt",
            },
            "a-typevar": {
                "files": {"demo/shared.pyi": "stubs/shared.pyi"},
                "diagnostics": "diagnostics/shared.txt",
            },
            "b-annotated": {
                "files": {"demo/alias.pyi": "stubs/shared.pyi"},
                "diagnostics": "diagnostics/shared.txt",
            },
            "c-annotated": {
                "files": {"demo/shared.pyi": "stubs/other.pyi"},
                "diagnostics": "diagnostics/other.txt",
            },
        },
    }
    environments = {
        "environments": {
            "env-c": {"snapshot_profiles": {"annotated": "c-annotated"}},
            "env-b": {"snapshot_profiles": {"annotated": "b-annotated"}},
            "env-a": {
                "snapshot_profiles": {
                    "typevar": "a-typevar",
                    "annotated": "a-annotated",
                },
            },
        },
    }
    return manifest, environments


def test_impact_lists_shared_paths_and_profiles_but_deduplicates_builds(
    tmp_path, impact_manifests
):
    manifest, environments = impact_manifests
    expected = tmp_path / "not-created"
    changed = expected / "stubs/shared.pyi"

    summary = snapshot_impact_summary(
        [changed, changed], manifest, environments, expected_root=expected
    )

    assert summary == "\n".join(
        [
            "Shared expectation impact (1 file):",
            "  stubs/shared.pyi",
            "    Generated paths: demo/alias.pyi, demo/shared.pyi",
            "    Profiles: a-annotated, a-typevar, b-annotated",
            "Affected environments (2): env-a, env-b",
            "Recheck every affected environment:",
            "  python tests/run.py --environment env-a -- -m integration",
            "  python tests/run.py --environment env-b -- -m integration",
        ]
    )
    assert not expected.exists(), "Impact reporting must not need fixture files"


def test_impact_is_deterministic_and_deduplicates_across_changed_files(
    tmp_path, impact_manifests
):
    manifest, environments = impact_manifests
    changed = [tmp_path / "stubs/shared.pyi", tmp_path / "stubs/common.pyi"]
    first = snapshot_impact_summary(
        changed, manifest, environments, expected_root=tmp_path
    )
    manifest["profiles"] = dict(reversed(list(manifest["profiles"].items())))
    environments["environments"] = dict(
        reversed(list(environments["environments"].items()))
    )

    second = snapshot_impact_summary(
        list(reversed(changed)), manifest, environments, expected_root=tmp_path
    )

    assert first == second
    commands = [
        line.strip() for line in first.splitlines() if line.startswith("  python")
    ]
    assert commands == [
        f"python tests/run.py --environment env-{name} -- -m integration"
        for name in ("a", "b", "c")
    ]


def test_diagnostic_impact_reports_one_case_per_environment(tmp_path, impact_manifests):
    manifest, environments = impact_manifests

    summary = snapshot_impact_summary(
        [tmp_path / "diagnostics/shared.txt"],
        manifest,
        environments,
        expected_root=tmp_path,
    )

    assert "Output: diagnostic stderr" in summary
    assert "Diagnostic cases: env-a-diagnostics, env-b-diagnostics" in summary
    assert "Profiles: a-annotated, a-typevar, b-annotated" in summary
    assert "Generated paths:" not in summary
    assert "env-c" not in summary
    assert summary.count("python tests/run.py --environment env-a ") == 1
    assert summary.count("python tests/run.py --environment env-b ") == 1


def test_impact_rejects_unknown_expectations(tmp_path, impact_manifests):
    manifest, environments = impact_manifests
    with pytest.raises(ValueError, match="No configured tests consume expectation"):
        snapshot_impact_summary(
            [tmp_path / "unknown.pyi"],
            manifest,
            environments,
            expected_root=tmp_path,
        )


def test_selected_update_is_deferred_until_success(example):
    expected, actual, artifacts = example
    (actual / "demo.pyi").write_text("value: str\n")
    updates = SnapshotUpdates({"first"})
    compare_snapshot("first", actual, artifacts, updates, expected_root=expected)
    assert (expected / "module.pyi").read_text() == "value: int\n"
    assert updates.commit() == [(expected / "module.pyi").resolve()]
    assert (expected / "module.pyi").read_text() == "value: str\n"


def test_conflicting_updates_to_shared_fixture_are_rejected(example):
    expected, actual, artifacts = example
    updates = SnapshotUpdates({"first", "second"})
    (actual / "demo.pyi").write_text("value: str\n")
    compare_snapshot("first", actual, artifacts, updates, expected_root=expected)
    (actual / "demo.pyi").write_text("value: float\n")
    with pytest.raises(AssertionError, match="Conflicting updates"):
        compare_snapshot("second", actual, artifacts, updates, expected_root=expected)
    with pytest.raises(ValueError, match="Conflicting updates"):
        updates.commit()
    assert (expected / "module.pyi").read_text() == "value: int\n"


def test_update_does_not_accept_unselected_case(example):
    expected, actual, artifacts = example
    (actual / "demo.pyi").write_text("value: str\n")
    with pytest.raises(AssertionError):
        compare_snapshot(
            "second",
            actual,
            artifacts,
            SnapshotUpdates({"first"}),
            expected_root=expected,
        )
    assert (expected / "module.pyi").read_text() == "value: int\n"


@pytest.mark.parametrize("change", ["missing", "extra"])
def test_update_requires_explicit_manifest_changes(example, change):
    expected, actual, artifacts = example
    if change == "missing":
        (actual / "demo.pyi").unlink()
    else:
        (actual / "unexpected.pyi").write_text("unexpected: str\n")
    with pytest.raises(AssertionError, match="explicit manifest change"):
        compare_snapshot(
            "first",
            actual,
            artifacts,
            SnapshotUpdates({"first"}),
            expected_root=expected,
        )


def test_update_is_disabled_in_ci(monkeypatch):
    monkeypatch.setenv("CI", "true")
    with pytest.raises(ValueError, match="disabled in CI"):
        SnapshotUpdates({"first"})


def test_update_rejects_cases_that_did_not_run():
    with pytest.raises(ValueError, match="did not run"):
        SnapshotUpdates({"not-selected-by-pytest"}).commit()


def test_update_detects_concurrent_fixture_edit(example):
    expected, actual, artifacts = example
    updates = SnapshotUpdates({"first"})
    (actual / "demo.pyi").write_text("value: str\n")
    compare_snapshot("first", actual, artifacts, updates, expected_root=expected)
    (expected / "module.pyi").write_text("value: float\n")
    with pytest.raises(ValueError, match="changed during"):
        updates.commit()
    assert (expected / "module.pyi").read_text() == "value: float\n"


def test_focused_module_update_still_checks_all_generated_paths(example):
    expected, actual, artifacts = example
    (actual / "unexpected.pyi").write_text("extra: str\n")
    with pytest.raises(AssertionError, match="Generated file paths differ"):
        compare_module(
            "first",
            "demo.pyi",
            actual,
            artifacts,
            SnapshotUpdates({"first"}),
            expected_root=expected,
        )
    assert (expected / "module.pyi").read_text() == "value: int\n"


@pytest.mark.parametrize("status", [0, 2, -11])
def test_exit_status_is_exact(status):
    result = subprocess.CompletedProcess([], status, stdout="", stderr="problem\n")
    with pytest.raises(AssertionError, match="Expected exit 1"):
        assert_process(result, returncode=1)


def test_matching_exit_status_is_accepted():
    result = subprocess.CompletedProcess([], 1, stdout="", stderr="problem\n")
    assert_process(result, returncode=1)


@pytest.mark.parametrize("stream", ["stdout", "stderr"])
def test_unexpected_success_stream_is_rejected(stream):
    streams = {"stdout": "", "stderr": ""}
    streams[stream] = "unexpected warning\n"
    result = subprocess.CompletedProcess([], 0, **streams)
    with pytest.raises(AssertionError, match=f"Unexpected {stream}"):
        assert_process(result, returncode=0, stderr="")


_ERROR = "pybind11_stubgen - [  ERROR] Invalid signature\n"
_WARNING = "pybind11_stubgen - [WARNING] Explanation\n - detail one\n - detail two\n"


@pytest.mark.parametrize(
    "actual",
    [
        _WARNING,  # Missing record.
        _ERROR + _ERROR + _WARNING,  # Multiplicity is meaningful.
        _ERROR + _WARNING.replace("detail two", "different detail"),
        _ERROR.replace("ERROR", "DEBUG") + _WARNING,
    ],
)
def test_diagnostic_differences_are_rejected(tmp_path, actual):
    expected = tmp_path / "expected.txt"
    expected.write_text(_ERROR + _WARNING)
    artifacts = tmp_path / "artifacts"
    with pytest.raises(AssertionError):
        compare_diagnostics("case", actual, expected, artifacts, SnapshotUpdates(set()))
    assert (artifacts / "stderr.diff").read_text()


def test_diagnostics_allow_record_order_but_preserve_multiline_format(tmp_path):
    expected = tmp_path / "expected.txt"
    expected.write_text(_ERROR + _WARNING)
    actual = _WARNING + _ERROR
    compare_diagnostics(
        "case", actual, expected, tmp_path / "artifacts", SnapshotUpdates(set())
    )
    assert render_diagnostics(parse_diagnostics(actual)) == actual
    assert len(parse_diagnostics(actual)) == 2


def test_unstructured_stderr_is_rejected():
    with pytest.raises(AssertionError, match="outside a log record"):
        parse_diagnostics("Traceback: unexpected failure\n")


def test_address_normalization_preserves_hexadecimal_values():
    message = "default=0xCAFE; <Thing object at 0xaAbBcC>"
    assert normalize_addresses(message) == (
        "default=0xCAFE; <Thing object at 0x1234abcd5678>"
    )


def test_hexadecimal_diagnostic_changes_are_not_normalized_away(tmp_path):
    expected = tmp_path / "expected.txt"
    expected.write_text(_ERROR.replace("Invalid signature", "Invalid expression 0x123"))
    actual = _ERROR.replace("Invalid signature", "Invalid expression 0x456")
    with pytest.raises(AssertionError):
        compare_diagnostics(
            "case", actual, expected, tmp_path / "artifacts", SnapshotUpdates(set())
        )


def test_syntax_is_checked_before_formatter(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "invalid.pyi").write_text("def broken(: ...\n")
    formatted = tmp_path / "formatted"
    with pytest.raises(AssertionError, match="Invalid raw generator output"):
        normalize_stubs(raw, formatted, python="3.10")
    assert not formatted.exists()


def test_normalization_is_independent_of_working_directory(tmp_path, monkeypatch):
    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "demo.pyi").write_text(
        "import pybind11_stubgen.typing_ext\nimport numpy\nimport typing\n"
        '__all__ = ["z", "a"]\na: int\nz: int\n'
    )
    first = tmp_path / "first"
    normalize_stubs(raw, first, python="3.10")
    other = tmp_path / "unrelated-project"
    other.mkdir()
    (other / "ruff.toml").write_text(
        'line-length = 20\n[format]\nquote-style = "single"\n'
    )
    monkeypatch.chdir(other)
    second = tmp_path / "second"
    normalize_stubs(raw, second, python="3.10")
    assert read_tree(first) == read_tree(second)
