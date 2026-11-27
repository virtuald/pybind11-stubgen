"""Check the typing decisions made by consumers of generated stubs.

The expectations here describe callers, independently of snapshot generation.
Unused-ignore checking makes negative examples fail if an annotation regresses
to Any or otherwise stops rejecting an invalid operation.
"""

from __future__ import annotations

import os
import subprocess
import sys
import types

import pytest

from pybind11_stubgen import main

MODULE_SOURCE = '''
def positional(value: int, /) -> int:
    return value


def overloaded(*args, **kwargs):
    """overloaded(*args, **kwargs)
Overloaded function.

1. overloaded(value: int) -> int

2. overloaded(value: str) -> str
"""
    return args[0]


class ReadOnly:
    @property
    def value(self) -> str:
        return "value"
'''


@pytest.fixture
def generated_stubs(tmp_path, monkeypatch):
    module = types.ModuleType("consumer_fixture")
    exec(MODULE_SOURCE, module.__dict__)
    monkeypatch.setitem(sys.modules, module.__name__, module)
    output = tmp_path / "stubs"
    main([module.__name__, "-o", str(output), "--exit-code"])
    assert (output / "consumer_fixture.pyi").is_file()
    return output


@pytest.mark.parametrize(
    "consumer",
    [
        pytest.param(
            """
from typing_extensions import assert_type
from consumer_fixture import ReadOnly, overloaded, positional

assert_type(positional(1), int)
assert_type(overloaded(1), int)
assert_type(overloaded("text"), str)
assert_type(ReadOnly().value, str)
""",
            id="precise-return-types",
        ),
        pytest.param(
            """
from consumer_fixture import positional

positional(value=1)  # type: ignore[call-arg]
""",
            id="positional-only-rejects-keyword",
        ),
        pytest.param(
            """
from consumer_fixture import positional

positional("text")  # type: ignore[arg-type]
""",
            id="wrong-argument-type-is-rejected",
        ),
        pytest.param(
            """
from consumer_fixture import overloaded

overloaded([])  # type: ignore[call-overload]
""",
            id="unmatched-overload-is-rejected",
        ),
        pytest.param(
            """
from consumer_fixture import ReadOnly

instance = ReadOnly()
instance.value = "new value"  # type: ignore[misc]
""",
            id="readonly-property-rejects-assignment",
        ),
    ],
)
def test_generated_stub_typing_contract(generated_stubs, tmp_path, consumer):
    source = tmp_path / "consumer.py"
    source.write_text(consumer, encoding="utf-8")
    environment = os.environ.copy()
    environment["MYPYPATH"] = str(generated_stubs)
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            "--strict",
            "--warn-unused-ignores",
            "--no-error-summary",
            "--no-incremental",
            "--cache-dir",
            str(tmp_path / "mypy-cache"),
            "--python-version",
            f"{sys.version_info.major}.{sys.version_info.minor}",
            str(source),
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
