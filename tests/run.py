#!/usr/bin/env python3
"""Run fast tests or one reproducible native compatibility environment.

Examples:
    python tests/run.py
    python tests/run.py --environment py312-pb30 -k eigen
    python tests/run.py --environment py313-pb213 --setup-only
    python tests/run.py --environment py312-pb30 --wheel dist/stubgen.whl

Native environments and snapshot profiles are defined in environments.json.
Dependency versions live in pyproject.toml and uv.lock. Test runs never change
tracked expectations or the Git index.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tests" / "environments.json"


def run(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None):
    print(f"+ {shlex.join(command)}", flush=True)
    return subprocess.run(command, cwd=cwd, env=env, check=True)


def output(command: list[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None):
    return subprocess.check_output(command, cwd=cwd, env=env, text=True).strip()


def environment_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def fixture_sources() -> list[str]:
    # Include new, uncommitted fixture source files as well as tracked ones.
    return output(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "tests/py-demo",
            "tests/demo-lib",
        ]
    ).splitlines()


def fixture_fingerprint(config: dict, python: Path, env: dict[str, str]) -> str:
    digest = hashlib.sha256()
    digest.update(json.dumps(config, sort_keys=True).encode())
    digest.update(output([str(python), "-VV"], env=env).encode())
    names = fixture_sources()
    names += ["tests/run.py", "pyproject.toml", "uv.lock"]
    for name in sorted(set(names)):
        path = ROOT / name
        if path.is_file():
            digest.update(name.encode())
            digest.update(path.read_bytes())
    for name in (
        "CC",
        "CXX",
        "CFLAGS",
        "CXXFLAGS",
        "LDFLAGS",
        "CMAKE_ARGS",
        "DEBUG",
        "CMAKE_GENERATOR",
        "ARCHFLAGS",
    ):
        digest.update(f"{name}={env.get(name, '')}".encode())
    return digest.hexdigest()


def build_fixture(
    uv: str,
    config: dict,
    env_id: str,
    env_root: Path,
    python: Path,
    env: dict[str, str],
    *,
    rebuild: bool,
) -> Path:
    stamp = env_root / "fixture-build.json"
    fingerprint = fixture_fingerprint(config, python, env)
    if stamp.exists() and not rebuild:
        previous = json.loads(stamp.read_text())
        if previous.get("fingerprint") == fingerprint:
            probe = subprocess.run(
                [str(python), "-c", "import demo._bindings"],
                cwd=env_root,
                env=env,
                capture_output=True,
            )
            if probe.returncode == 0:
                print(f"Reusing compiled demo fixture for {env_id}", flush=True)
                return stamp

    source = env_root / "pybind11"
    ref = config["pybind11_ref"]
    if not (source / ".git").is_dir():
        source.mkdir(parents=True, exist_ok=True)
        run(["git", "init", "--quiet", str(source)])
        run(
            [
                "git",
                "remote",
                "add",
                "origin",
                "https://github.com/pybind/pybind11.git",
            ],
            cwd=source,
        )
    current = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=source,
        text=True,
        capture_output=True,
    )
    if current.returncode or current.stdout.strip() != ref:
        run(["git", "fetch", "--depth", "1", "origin", ref], cwd=source)
        run(["git", "checkout", "--detach", "--quiet", "FETCH_HEAD"], cwd=source)
    if output(["git", "rev-parse", "HEAD"], cwd=source) != ref:
        raise RuntimeError(f"pybind11 checkout does not match the pinned commit: {ref}")

    build_env = dict(env)
    build_env["CMAKE_PREFIX_PATH"] = output(
        [str(python), "-m", "cmeel", "cmake"], env=env
    )
    build_env["CMAKE_ARGS"] = shlex.join(
        [
            *shlex.split(env.get("CMAKE_ARGS", "")),
            f"-DSTUBGEN_PYBIND11_SOURCE={source}",
        ]
    )
    build_env["STUBGEN_TEST_BUILD_ROOT"] = str(env_root / "build")
    build_env.setdefault("CMAKE_BUILD_PARALLEL_LEVEL", "2")
    # A changed source set or toolchain must not inherit stale generated files.
    # Unchanged fixtures return above and retain the entire installed build.
    if (env_root / "build").exists():
        shutil.rmtree(env_root / "build")
    # Setuptools writes egg-info beside setup.py, even with a separate build
    # directory. Isolate the source as well so parallel environments cannot
    # overwrite each other's metadata or build products.
    fixture_source = env_root / "fixture-source"
    if fixture_source.exists():
        shutil.rmtree(fixture_source)
    for name in fixture_sources():
        path = ROOT / name
        if path.is_file():
            target = fixture_source / Path(name).relative_to("tests")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
    # The environment already contains pinned tools. Do not resolve NumPy again,
    # create another build environment, or reuse a stale local-source wheel.
    run(
        [
            uv,
            "pip",
            "install",
            "--python",
            str(python),
            "--no-deps",
            "--no-build-isolation",
            "--no-cache",
            "--reinstall-package",
            "py-demo",
            str(fixture_source / "py-demo"),
        ],
        env=build_env,
    )
    details = json.loads(
        output(
            [
                str(python),
                "-c",
                "import demo._bindings, importlib.metadata, json, sys; "
                "print(json.dumps({'fixture_module': demo._bindings.__file__, "
                "'python_full_version': sys.version, "
                "'dependencies': {n: importlib.metadata.version(n) for n in "
                "['numpy', 'scipy', 'cmake', 'ninja', 'setuptools', 'wheel']}}))",
            ],
            cwd=env_root,
            env=env,
        )
    )
    details.update(
        environment=env_id,
        python=config["python"],
        pybind11_version=config["pybind11"],
        pybind11_ref=ref,
        fingerprint=fingerprint,
    )
    stamp.write_text(json.dumps(details, indent=2) + "\n")
    return stamp


def main() -> int:
    manifest = json.loads(MANIFEST.read_text())
    configurations = manifest["environments"]
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--environment", "-e", choices=configurations)
    parser.add_argument(
        "--python",
        help="Interpreter path or version; native runs must match their environment",
    )
    parser.add_argument(
        "--wheel",
        type=Path,
        help="Test this built wheel instead of an editable source install",
    )
    parser.add_argument(
        "--setup-only",
        action="store_true",
        help="Prepare the environment without running pytest",
    )
    parser.add_argument("--rebuild-fixture", action="store_true")
    parser.add_argument("--list", action="store_true", help="List native environments")
    parser.add_argument(
        "--matrix",
        action="store_true",
        help="Print the native GitHub Actions matrix as JSON",
    )
    parser.add_argument(
        "--python-versions",
        action="store_true",
        help="Print supported test Python versions as JSON",
    )
    args, pytest_args = parser.parse_known_args()
    if pytest_args[:1] == ["--"]:
        pytest_args = pytest_args[1:]
    if args.matrix:
        print(
            json.dumps(
                {
                    "include": [
                        {"environment": k, "python": v["python"]}
                        for k, v in configurations.items()
                    ]
                }
            )
        )
        return 0
    if args.python_versions:
        print(json.dumps(sorted({v["python"] for v in configurations.values()})))
        return 0
    if args.list:
        for name, config in configurations.items():
            print(
                f"{name}: Python {config['python']}, pybind11 {config['pybind11']}, "
                f"{', '.join(config['snapshot_profiles'])}"
            )
        return 0
    if args.wheel:
        args.wheel = args.wheel.resolve()
        if not args.wheel.is_file():
            parser.error(f"Wheel does not exist: {args.wheel}")
    uv = shutil.which("uv")
    if uv is None:
        parser.error("uv is required; install uv before running tests/run.py")

    config = configurations.get(args.environment)
    requested_python = args.python or (
        config["python"]
        if config
        else f"{sys.version_info.major}.{sys.version_info.minor}"
    )
    # Managed interpreters include development headers. An explicit interpreter
    # also supports system/package-manager and CI installations.
    python_selector = ["--python", requested_python]
    if not args.python:
        python_selector.append("--managed-python")
    python_label = requested_python.replace(".", "")
    if os.sep in python_label:
        python_label = hashlib.sha256(requested_python.encode()).hexdigest()[:8]
    env_id = args.environment or f"unit-py{python_label}"
    env_root = ROOT / ".test-envs" / env_id
    env_root.mkdir(parents=True, exist_ok=True)
    venv = env_root / "venv"
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env.pop("STUBGEN_TEST_WHEEL", None)
    if args.wheel:
        env["STUBGEN_TEST_WHEEL"] = str(args.wheel)
    env["UV_PROJECT_ENVIRONMENT"] = str(venv)
    env["VIRTUAL_ENV"] = str(venv)
    groups = manifest["dependency_groups"] if config else ["test"]
    run(
        [
            uv,
            "sync",
            "--frozen",
            "--inexact",
            "--no-install-project",
            "--no-default-groups",
            *python_selector,
            *[item for group in groups for item in ("--group", group)],
        ],
        env=env,
    )
    python = environment_python(venv)
    env["PATH"] = str(python.parent) + os.pathsep + env.get("PATH", "")
    actual_python = output(
        [
            str(python),
            "-c",
            "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')",
        ],
        env=env,
    )
    if config and actual_python != config["python"]:
        parser.error(
            f"{args.environment} requires Python {config['python']}, got {actual_python}"
        )
    install = [
        uv,
        "pip",
        "install",
        "--python",
        str(python),
        "--no-deps",
        "--no-build-isolation",
        "--reinstall-package",
        "pybind11-stubgen",
    ]
    install += [str(args.wheel)] if args.wheel else ["--editable", str(ROOT)]
    run(install, env=env)
    if config:
        stamp = build_fixture(
            uv, config, env_id, env_root, python, env, rebuild=args.rebuild_fixture
        )
        env["STUBGEN_TEST_ENVIRONMENT"] = env_id
        env["STUBGEN_TEST_FIXTURE_METADATA"] = str(stamp)
    if args.setup_only:
        print(f"Prepared {env_id}: {python}", flush=True)
        return 0

    work = env_root / "work"
    work.mkdir(exist_ok=True)
    command = [str(python), "-m", "pytest", str(ROOT / "tests")]
    if config:
        command += ["--integration", "--test-environment", env_id]
    command += pytest_args
    # Running outside the checkout proves --wheel jobs import the installed
    # package. Pytest still discovers the repository tests and configuration.
    return subprocess.run(command, cwd=work, env=env).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except subprocess.CalledProcessError as exc:
        raise SystemExit(exc.returncode) from exc
