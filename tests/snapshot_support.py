"""Small, explicit helpers for the generated-stub integration tests.

Expected files are inputs, never a directory in which the generator runs.
Only ``SnapshotUpdates.commit`` writes them, after the whole test run succeeds.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TESTS_ROOT = Path(__file__).resolve().parent
EXPECTED_ROOT = TESTS_ROOT / "expected"


def load_manifest(root: Path = EXPECTED_ROOT) -> dict:
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if manifest["schema_version"] != 1:
        raise ValueError("Unsupported snapshot manifest schema")
    return manifest


def fixture_paths(profile: str, root: Path = EXPECTED_ROOT) -> dict[str, Path]:
    manifest = load_manifest(root)
    try:
        selected = manifest["profiles"][profile]["files"]
    except KeyError as error:
        raise ValueError(f"Unknown snapshot profile: {profile}") from error
    common = manifest["common"]
    overlap = common.keys() & selected.keys()
    if overlap:
        raise ValueError(f"Ambiguous common/profile snapshots: {sorted(overlap)}")
    paths = {}
    for destination, source in (common | selected).items():
        destination_path = Path(destination)
        source_path = (root / source).resolve()
        if destination_path.is_absolute() or ".." in destination_path.parts:
            raise ValueError(f"Invalid generated path: {destination}")
        if not source_path.is_relative_to(root.resolve()):
            raise ValueError(f"Snapshot escapes expectation directory: {source}")
        if not source_path.is_file():
            raise ValueError(f"Missing expected fixture: {source_path}")
        paths[destination] = source_path
    return paths


def diagnostic_path(profile: str, root: Path = EXPECTED_ROOT) -> Path:
    manifest = load_manifest(root)
    try:
        relative = manifest["profiles"][profile]["diagnostics"]
    except KeyError as error:
        raise ValueError(f"Unknown snapshot profile: {profile}") from error
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"Invalid diagnostic fixture: {relative}")
    return path


def snapshot_impact_summary(
    changed: list[Path],
    manifest: dict,
    environment_manifest: dict,
    *,
    expected_root: Path = EXPECTED_ROOT,
) -> str:
    """Describe shared consumers without reading files or changing expectations.

    ``changed`` contains absolute paths under ``expected_root``, as returned by
    ``SnapshotUpdates.commit``. Both manifests are supplied by the caller so the
    report is independent of the working directory and installed test packages.
    """
    sources = set()
    for path in changed:
        relative = path.relative_to(expected_root)
        if ".." in relative.parts:
            raise ValueError(f"Expectation escapes expectation directory: {path}")
        sources.add(relative.as_posix())
    if not sources:
        return ""

    profile_environments: dict[str, set[str]] = {}
    diagnostic_environments: dict[str, set[str]] = {}
    for environment_id, environment in environment_manifest["environments"].items():
        for profile in environment["snapshot_profiles"].values():
            if profile not in manifest["profiles"]:
                raise ValueError(f"Unknown snapshot profile: {profile}")
            profile_environments.setdefault(profile, set()).add(environment_id)
        # Diagnostics are generated once per environment, using its annotated
        # profile's reference. TypeVar mode does not add another diagnostic run.
        annotated = environment["snapshot_profiles"]["annotated"]
        diagnostic = manifest["profiles"][annotated]["diagnostics"]
        diagnostic_environments.setdefault(diagnostic, set()).add(environment_id)

    noun = "file" if len(sources) == 1 else "files"
    lines = [f"Shared expectation impact ({len(sources)} {noun}):"]
    affected_environments = set()
    for source in sorted(sources):
        generated_paths = set()
        profiles = set()
        environments = set(diagnostic_environments.get(source, ()))
        for profile, spec in manifest["profiles"].items():
            overlap = manifest["common"].keys() & spec["files"].keys()
            if overlap:
                raise ValueError(
                    f"Ambiguous common/profile snapshots: {sorted(overlap)}"
                )
            paths = {
                destination
                for destination, expected in (
                    manifest["common"] | spec["files"]
                ).items()
                if expected == source
            }
            if paths or spec["diagnostics"] == source:
                profiles.add(profile)
            if paths:
                generated_paths.update(paths)
                if profile not in profile_environments:
                    raise ValueError(f"No test environment consumes profile: {profile}")
                environments.update(profile_environments[profile])
        if not profiles or not environments:
            raise ValueError(f"No configured tests consume expectation: {source}")

        lines.append(f"  {source}")
        if generated_paths:
            lines.append(f"    Generated paths: {', '.join(sorted(generated_paths))}")
        if source in diagnostic_environments:
            lines.append("    Output: diagnostic stderr")
            cases = [
                environment_id + "-diagnostics"
                for environment_id in sorted(diagnostic_environments[source])
            ]
            lines.append(f"    Diagnostic cases: {', '.join(cases)}")
        lines.append(f"    Profiles: {', '.join(sorted(profiles))}")
        affected_environments.update(environments)

    names = sorted(affected_environments)
    lines.append(f"Affected environments ({len(names)}): {', '.join(names)}")
    lines.append("Recheck every affected environment:")
    for name in names:
        command = [
            "python",
            "tests/run.py",
            "--environment",
            name,
            "--",
            "-m",
            "integration",
        ]
        lines.append("  " + shlex.join(command))
    return "\n".join(lines)


def read_tree(root: Path) -> dict[str, bytes]:
    files = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise AssertionError(f"Unexpected symlink in generated output: {path}")
        if path.is_file():
            files[path.relative_to(root).as_posix()] = path.read_bytes()
    return files


def tree_diff(expected: dict[str, bytes], actual: dict[str, bytes]) -> str:
    """Include the complete path set as well as content differences."""
    differences = []
    for path in sorted(expected.keys() - actual.keys()):
        differences.append(f"Missing generated file: {path}\n")
    for path in sorted(actual.keys() - expected.keys()):
        differences.append(f"Unexpected generated file: {path}\n")
    for path in sorted(expected.keys() & actual.keys()):
        if expected[path] != actual[path]:
            differences.extend(
                difflib.unified_diff(
                    expected[path].decode("utf-8").splitlines(keepends=True),
                    actual[path].decode("utf-8").splitlines(keepends=True),
                    fromfile=f"expected/{path}",
                    tofile=f"actual/{path}",
                )
            )
    return "".join(differences)


def assert_process(
    result: subprocess.CompletedProcess,
    *,
    returncode: int,
    stdout: str = "",
    stderr: str | None = None,
) -> None:
    assert result.returncode == returncode, (
        f"Expected exit {returncode}, got {result.returncode}\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )
    assert result.stdout == stdout, f"Unexpected stdout:\n{result.stdout}"
    if stderr is not None:
        assert result.stderr == stderr, f"Unexpected stderr:\n{result.stderr}"


def assert_raw_syntax(root: Path) -> None:
    files = sorted(root.rglob("*.pyi"))
    assert files, "The generator did not produce any .pyi files"
    failures = []
    for path in files:
        try:
            ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError as error:
            failures.append(f"{path.relative_to(root)}:{error.lineno}: {error.msg}")
    assert not failures, "Invalid raw generator output:\n" + "\n".join(failures)


def normalize_stubs(raw: Path, formatted: Path, *, python: str) -> None:
    # Check the product's raw output before Ruff is allowed to change anything.
    assert_raw_syntax(raw)
    shutil.copytree(raw, formatted)
    config = str(EXPECTED_ROOT / "snapshot-ruff.toml")
    target = "py" + python.replace(".", "")
    for action in (
        ["format", "--no-cache", "--config", config, "--target-version", target],
        [
            "check",
            "--no-cache",
            "--config",
            config,
            "--target-version",
            target,
            "--select",
            "I,RUF022",
            "--fix",
        ],
    ):
        result = subprocess.run(
            [sys.executable, "-m", "ruff", *action, str(formatted)],
            cwd=formatted,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"Ruff failed:\n{result.stdout}\n{result.stderr}"


_LOG_HEADER = re.compile(r"^pybind11_stubgen - \[([ A-Z]+)\] (.*)$")
_OBJECT_ADDRESS = re.compile(r"(?<= object at )0x[0-9a-fA-F]+")


def normalize_addresses(stderr: str) -> str:
    # Preserve meaningful hexadecimal defaults; only object repr addresses vary.
    return _OBJECT_ADDRESS.sub("0x1234abcd5678", stderr)


@dataclass(frozen=True, order=True)
class Diagnostic:
    level: str
    message: str


def parse_diagnostics(stderr: str) -> list[Diagnostic]:
    """Preserve repeated records and each record's multiline message."""
    records: list[Diagnostic] = []
    level = None
    lines: list[str] = []
    for line in normalize_addresses(stderr).splitlines():
        match = _LOG_HEADER.fullmatch(line)
        if match is not None:
            if level is not None:
                records.append(Diagnostic(level, "\n".join(lines)))
            level = match[1].strip()
            lines = [match[2]]
        elif level is None:
            raise AssertionError(f"Unexpected stderr outside a log record: {line}")
        else:
            lines.append(line)
    if level is not None:
        records.append(Diagnostic(level, "\n".join(lines)))
    return records


def render_diagnostics(records: list[Diagnostic]) -> str:
    return "".join(
        f"pybind11_stubgen - [{record.level:>7}] {record.message}\n"
        for record in records
    )


class SnapshotUpdates:
    """Accumulate selected updates and reject contradictory shared expectations."""

    def __init__(self, selected: set[str]):
        if selected and os.environ.get("CI"):
            raise ValueError("--update-expected is disabled in CI")
        self.selected = selected
        self.seen: set[str] = set()
        self.proposals: dict[Path, tuple[bytes, bytes, str]] = {}
        self.conflicts: set[Path] = set()

    def accepts(self, case: str) -> bool:
        if case in self.selected:
            self.seen.add(case)
            return True
        return False

    def propose(self, case: str, path: Path, content: bytes) -> None:
        path = path.resolve()
        assert case in self.selected, f"Update was not selected: {case}"
        self.seen.add(case)
        if path in self.proposals:
            _, previous, previous_case = self.proposals[path]
            if content != previous:
                self.conflicts.add(path)
                raise AssertionError(
                    f"Conflicting updates to shared expectation {path}: "
                    f"{previous_case} and {case} produced different bytes"
                )
        else:
            self.proposals[path] = (path.read_bytes(), content, case)

    def commit(self) -> list[Path]:
        if self.conflicts:
            raise ValueError(
                f"Conflicting updates were proposed: {sorted(self.conflicts)}"
            )
        missing = self.selected - self.seen
        if missing:
            raise ValueError(f"Selected update cases did not run: {sorted(missing)}")
        # Validate the complete transaction before writing any expectation.
        for path, (original, _, _) in self.proposals.items():
            if path.read_bytes() != original:
                raise ValueError(f"Expectation changed during the test run: {path}")
        changed = []
        for path, (original, content, _) in self.proposals.items():
            if original != content:
                temporary = path.with_name(path.name + ".updating")
                temporary.write_bytes(content)
                temporary.replace(path)
                changed.append(path)
        return changed


def compare_snapshot(
    profile: str,
    actual_root: Path,
    artifact_dir: Path,
    updates: SnapshotUpdates,
    *,
    expected_root: Path = EXPECTED_ROOT,
) -> None:
    paths = fixture_paths(profile, expected_root)
    expected = {name: path.read_bytes() for name, path in paths.items()}
    actual = read_tree(actual_root)
    difference = tree_diff(expected, actual)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "stubs.diff").write_text(difference, encoding="utf-8")
    if updates.accepts(profile):
        assert expected.keys() == actual.keys(), (
            "Updating file paths requires an explicit manifest change.\n" + difference
        )
        for name, path in paths.items():
            updates.propose(profile, path, actual[name])
    else:
        assert not difference, difference + f"\nArtifacts: {artifact_dir}"


def compare_file_set(
    profile: str,
    actual_root: Path,
    artifact_dir: Path,
    *,
    expected_root: Path = EXPECTED_ROOT,
) -> None:
    expected = dict.fromkeys(fixture_paths(profile, expected_root), b"")
    actual = dict.fromkeys(read_tree(actual_root), b"")
    difference = tree_diff(expected, actual)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "paths.diff").write_text(difference, encoding="utf-8")
    assert not difference, (
        "Generated file paths differ; change the manifest explicitly if intended.\n"
        + difference
        + f"\nArtifacts: {artifact_dir}"
    )


def compare_module(
    profile: str,
    module: str,
    actual_root: Path,
    artifact_dir: Path,
    updates: SnapshotUpdates,
    *,
    expected_root: Path = EXPECTED_ROOT,
) -> None:
    # Even a focused `-k eigen` update may not bless missing/extra output files.
    compare_file_set(profile, actual_root, artifact_dir, expected_root=expected_root)
    expected_path = fixture_paths(profile, expected_root)[module]
    actual = (actual_root / module).read_bytes()
    difference = tree_diff({module: expected_path.read_bytes()}, {module: actual})
    diff_path = artifact_dir / "diffs" / (module + ".diff")
    diff_path.parent.mkdir(parents=True, exist_ok=True)
    diff_path.write_text(difference, encoding="utf-8")
    if updates.accepts(profile):
        updates.propose(profile, expected_path, actual)
    else:
        assert not difference, (
            f"Profile: {profile}\nExpected fixture: {expected_path}\n"
            + difference
            + f"\nArtifacts: {diff_path}"
        )


def compare_diagnostics(
    case: str,
    actual: str,
    expected_path: Path,
    artifact_dir: Path,
    updates: SnapshotUpdates,
) -> None:
    # Traversal/log-record order is not an API; severity, content, order inside
    # a multiline record, and record multiplicity all remain significant.
    expected_records = sorted(parse_diagnostics(expected_path.read_text("utf-8")))
    actual_records = sorted(parse_diagnostics(actual))
    expected_text = render_diagnostics(expected_records)
    actual_text = render_diagnostics(actual_records)
    difference = "".join(
        difflib.unified_diff(
            expected_text.splitlines(keepends=True),
            actual_text.splitlines(keepends=True),
            fromfile="expected/stderr",
            tofile="actual/stderr",
        )
    )
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / "stderr.diff").write_text(difference, encoding="utf-8")
    if updates.accepts(case):
        updates.propose(case, expected_path, actual_text.encode("utf-8"))
    else:
        assert expected_records == actual_records, (
            difference + f"\nArtifacts: {artifact_dir}"
        )
