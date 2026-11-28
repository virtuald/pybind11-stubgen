# Testing pybind11-stubgen

The suite has two complementary parts. Small behavior tests explain the intended
parsing, printing, CLI, and typing contracts. Native integration tests run the
complete generator against real pybind11 bindings and compare shared expected
files. Ordinary test runs do not modify expectations or the Git index.

## Run a focused test first

Install [uv](https://docs.astral.sh/uv/), then run:

```bash
python tests/run.py
python tests/run.py -k positional_only
python tests/run.py -k readonly
```

The runner prepares a separate environment under `.test-envs/` from the locked
`test` dependency group. No C++ compiler or native demo is needed for these tests.
It prefers a uv-managed interpreter, which includes development headers. Use
`--python /path/to/python` to select an existing interpreter explicitly.

If you already use the project's uv environment, the shorter direct invocation
is also available:

```bash
uv run --frozen --no-default-groups --group test pytest
uv run --frozen --no-default-groups --group test pytest tests/test_signatures.py
```

Native tests are skipped unless `--integration` is supplied. Do not enable them
in an arbitrary environment: the native runner also verifies and records which
fixture was built.

## Run a native compatibility environment

```bash
python tests/run.py --list
python tests/run.py --environment py312-pb30
python tests/run.py --environment py312-pb30 -k eigen
```

Native builds require Git and a C++17 compiler. CMake, Ninja, Eigen, NumPy, SciPy,
and the Python test tools come from the locked dependency groups. The runner
checks out the exact pybind11 commit named in [`environments.json`](environments.json),
builds the demo with that interpreter, and installs it without resolving its
dependencies again.

The C++ fixture still represents a mixed Python/native package:

1. [`demo-lib`](demo-lib) contains the C++ library.
2. [`py-demo/bindings`](py-demo/bindings) builds the extension and its submodules.
3. [`py-demo/demo`](py-demo/demo) supplies the Python package and Python fixtures.

Each environment has its own virtual environment and build directory. Changing
a generator test does not require recompiling the demo. Changing fixture
sources, the pybind11 revision, interpreter, relevant compiler settings, or the
locked dependencies invalidates the fixture cache. Changes to the runner itself
also invalidate it conservatively. To force a clean rebuild:

```bash
python tests/run.py --environment py312-pb30 --rebuild-fixture
```

The `fixture-build.json` under that environment records the pybind11 commit,
interpreter, installed dependency versions, and fixture fingerprint. CI uploads
it with the test results. Python versions and native CI configurations are read
from the same manifest used locally:

```bash
python tests/run.py --python-versions
python tests/run.py --matrix
```

Multiple NumPy rendering profiles share one build where the compatibility matrix
calls for both. Separate environments can run concurrently; do not run two
builds or two expectation-update commands for the same environment concurrently.

## Understand an integration failure

The harness generates into a fresh temporary directory. It first checks the
generator's exit status and raw Python syntax, then compares the complete output
path set and the contents of each file. Module comparisons are independent test
items, so one mismatch does not hide the others or the diagnostic tests.

Failures identify the compatibility profile, logical output path, and selected
expected file. Unified diffs and actual outputs are retained for inspection.
To choose their location:

```bash
python tests/run.py --environment py312-pb30 -- \
  --snapshot-artifacts /absolute/path/to/results
```

The integration snapshots retain the historical Ruff formatting step. Its
version is pinned in the test dependencies, and the harness uses explicit
settings independent of the temporary directory. Small printer tests compare
raw output, including delimiters, escaping, and declaration order; formatting
is not allowed to repair their expectations.

Diagnostics are compared as complete log records, including multiline messages
and duplicate counts. Record order is not part of that comparison. Only unstable
object-repr addresses are normalized; literal hexadecimal values are preserved.
CLI tests separately check exit status, diagnostic context, and the absence of
output on fatal errors or dry runs.

## How shared expectations are selected

[`expected/manifest.json`](expected/manifest.json) maps logical generated paths
to readable `.pyi` files. The `common` mapping contains files shared by every
profile. Each profile explicitly supplies the remaining files and its diagnostic
expectation. Every output path must select exactly one file. An unknown profile
is an error; there is no nearest-version fallback.

For example, the NumPy module has named expectations for pybind11 2 annotated
mode, pybind11 2 TypeVar mode, and pybind11 3. A change shared by several
environments is stored and reviewed once, then checked in each of those
environments. The expected output path set is checked separately, so sharing
does not conceal a missing module.

Do not normalize meaningful differences away. Argument protocols versus return
types, positional-only markers, overload ordering, imports, enum members, and
getter/setter distinctions are contracts. Add a named variant only when a
compatibility difference justifies it, and explain that difference in the
manifest or this guide.

The initial migration from commit `3052d9f` shared 310 stored `.pyi` files as 59
distinct files without changing any expected byte. All 13 original profiles
were checked path-for-path and byte-for-byte. [`expected/migration.json`](expected/migration.json)
records the original tree digests. Those digests document the mechanical
migration; later deliberate behavior corrections are separate commits and are
not expected to retain the original digests.

For the implementation's review order, behavior corrections, and completed
validation, see [the migration notes](MIGRATION.md). The [follow-up notes](FOLLOWUP.md)
describe the later refinements and the separate `review-series` branch, which
organizes the same final tree into infrastructure, packaging, and generator
changes for upstream review.

## Update expectations explicitly

First read the failure and decide why the new output is correct. Add or adjust a
small behavior test that explains the rule when the change is semantic. Then
update a selected profile:

```bash
python tests/run.py --environment py312-pb30 -- \
  --update-expected py312-pb30-annotated
```

Use pytest selection to restrict the affected cases, for example `-k functions`.
The update option takes a profile name and can be repeated. Diagnostic updates
use the explicit name `ENVIRONMENT-diagnostics`, for example
`--update-expected py312-pb30-diagnostics -k test_demo_diagnostics`. It does not
stage files, create new compatibility variants, or silently accept added/missing
output paths. Conflicting updates to a shared expected file in one run fail.
Updates are rejected in CI.

After a successful update, the report lists each changed expectation, its
logical output paths, and every profile that consumes it. It also translates
those profiles into environment names and prints one native-test command per
affected environment. A build that supplies two profiles appears only once in
that command list. Diagnostic changes report their consuming profiles and
diagnostic test cases as well.

Review `git diff`, then run every environment sharing the changed expectation.
An update from one environment establishes a candidate expectation, not proof
that all its consumers agree. Keep formatter upgrades, dependency changes,
mechanical fixture moves, and semantic generator changes in separate commits
where practical.

## Choose the smallest useful regression test

| Behavior | Where to test it |
| --- | --- |
| Argument kinds, overloads, defaults, signature strings | `test_signatures.py` |
| Module context, imports, aliases, properties | `test_parser_behavior.py` |
| Exact syntax, escaping, class ordering | `test_printer.py` |
| Package/module paths and file extensions | `test_writer.py` |
| Flags, suppression, status codes, dry runs, multiple modules | `test_cli.py` |
| Inferred types and rejected consumer operations | `test_typing_consumers.py` |
| Wheel contents, typing marker, and installed entry point | `test_packaging.py` |
| Actual pybind11 descriptors and version-specific input formats | Native fixtures plus `test_demo.py` |
| Comparison, update, and profile-selection failures | `test_snapshot_harness.py` |

Put short inputs and explicit expectations next to each other. Prefer checking
the behavior through the real parser factory over mocking the mixin hierarchy.
Module parsing establishes state used by import resolution and diagnostics;
direct calls into arbitrary parser methods do not always have that context.

### Parse a small module with the real parser

The shared `make_module` fixture creates a real module and registers it in
`sys.modules` for the duration of the test. `parse_module(module, options=())`
constructs the configured parser, calls `handle_module()` using the module's
qualified name, and calls `finalize()`. It returns the ordinary `Module` result;
assert directly on the fields relevant to the regression.

For a known pybind-style signature, give a generic Python function that
docstring and parse its containing module. The generic `*args, **kwargs`
signature lets the configured parser exercise docstring extraction. This tests
interpretation of the supplied text; native fixtures establish which input a
particular pybind11 version actually emits.

```python
import logging

from pybind11_stubgen.printer import Printer


def test_python_comparison(make_module, parse_module, caplog):
    module = make_module("_stubgen_comparison", "def f(*args, **kwargs): pass")
    module.f.__doc__ = "f(value: typing.Annotated[int, 0 < 3], count: int = 2) -> None"

    with caplog.at_level(logging.WARNING, logger="pybind11_stubgen"):
        result = parse_module(module)

    assert Printer(invalid_expr_as_ellipses=True).print_function(result.functions[0]) == [
        "def f(value: typing.Annotated[int, 0 < 3], count: int = 2) -> None:",
        "    ...",
    ]
    assert caplog.record_tuples == []
```

Use `options=("--numpy-array-use-type-var",)` to exercise parser configuration
through the actual argument parser. For lower-level tests, `parser` supplies the
default configured instance and `make_parser` constructs additional instances. Tests
of state across modules must deliberately reuse one parser and finalize after
the last module; `parse_module` creates a fresh instance on each call.

### Pair a reproducer with behavior the fix must preserve

When changing recognition rules, filtering, or exception handling, write the
reported failing example and a nearby case that must keep working. Keep the
input and its explicit expectation together. Examples from the case studies:

| Fix | Reproducer | Preservation case |
| --- | --- | --- |
| C++ template brackets | Commas inside nested templates | A Python comparison such as `0 < 3` remains valid |
| Class introspection failure | A descriptor raises `TypeError` | A healthy sibling still parses; later parsing errors remain visible |
| Internal metadata filtering | Runtime metadata becomes a field | Public fields and methods remain present |
| Wheel package discovery | Tests enter the distribution | The package, typing marker, and CLI entry point remain included |

Run the reproducer before applying the fix and check that it fails for the
intended reason. A misspelled input or an incorrect positive-control expectation
does not establish a regression. Record the before/after result in the change
description; a short command and failure explanation are sufficient.

Check the intended signature or result, including argument kinds and types
when they matter. Successful recovery to a generic signature can still lose
information. When diagnostics are part of the behavior, compare complete log
records, including their severity, context, and counts. Use a multiset if order
is intentionally unspecified. For valid input, explicitly check for unexpected
diagnostics where entering an error-recovery path would be a regression.

Keep already-passing preservation cases in the ordinary suite. Attach unresolved
reproducers to the pending fix or an explicit experimental branch; do not merge
a patch solely because its reported examples pass. Existing coverage can be
enough: the positional-only delimiter tests already exposed the incomplete
fix in PR #327 without another duplicate test.

Use real bindings when the property under test is pybind11's runtime behavior.
Use signature strings or tiny Python modules when testing how a known input is
interpreted. Keep complete integration expectations for imports, exports,
cross-symbol references, and writer behavior that isolated snippets cannot
fully establish.

The consumer tests generate stubs and run pinned mypy against positive and
negative callers. `assert_type` checks precise inferred types, while targeted
ignores with unused-ignore checking ensure invalid operations stay invalid.
Deliberately flawed bindings and intentionally invalid-expression output are
tested separately from these valid typing examples.

With `--wheel`, the packaging test inspects that exact wheel. Without it, the
test copies the source into a temporary directory and builds a wheel offline
using `uv` and the current test interpreter's locked backend. This source mode
requires `uv` on `PATH`, also when invoking pytest directly. Build products,
egg metadata, bytecode, and Ruff caches are excluded from the copy. CI retains
its normal isolated `uv build` before testing the resulting distribution.
[The PR case studies](CASE_STUDIES.md) record actual regression-test additions,
before/after results, and measured churn.

## Test the built distribution

```bash
uv build
python tests/run.py --wheel dist/pybind11_stubgen-3.0.0-py3-none-any.whl
python tests/run.py --environment py312-pb30 \
  --wheel dist/pybind11_stubgen-3.0.0-py3-none-any.whl -- \
  --junitxml=/absolute/path/to/native.xml
```

Pass `--wheel` to a native run as well to use that distribution. The runner starts
pytest outside the checkout so an installed-wheel run cannot accidentally rely
on the source directory being the current working directory. It also passes
the resolved artifact to the packaging check through `STUBGEN_TEST_WHEEL`; a
source-mode run clears an inherited selection. CI exercises the built wheel
across the supported Python versions and native configurations, and retains a
separate pinned Gemmi smoke job.

`tox` runs the fast suite by default. A named native environment, for example
`tox -e py312-pb30`, delegates to the same runner rather than defining another
set of dependency/version choices.
