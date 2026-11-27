# Regression-test case studies from open pull requests

This report records the `regression-case-studies` branch. The later
[`testing-followup` revision](FOLLOWUP.md) retains these regressions and improves
test authoring, wheel selection, and snapshot impact reporting. In particular,
the packaging experiment below builds a wheel from source; the follow-up also
inspects the exact artifact supplied through the runner's `--wheel` option.

## Result

Starting with the previous testing-overhaul deliverable, commit
`ed8e7acfb54c32788a9894b039a8c1f86c0b80f2`, three passing case studies required
**124 added test lines across two test files**, with no snapshot, native-fixture,
dependency, or harness changes. The passing branch is `regression-case-studies`.

A fourth candidate demonstrates why a passing reproducer alone is insufficient:
the exact PR #311 patch fixes the reported C++ examples but breaks a valid Python
comparison annotation. Its intentionally failing experiment is preserved on
`case/pr311`, separately from the passing branch.

The existing tests also expose an incomplete fix in PR #327. Replaying that PR's
exact snapshot changes through the shared manifest reduces 18 files and 176
changed lines to 10 files and 90 changed lines. Shared snapshots reduce repeated
review, while small behavior tests establish which change is correct.

## Method and source revisions

Each experiment used an isolated Git worktree based on `ed8e7ac`. New regression
tests were run before the source fix and again afterward. Tests use the real
configured parser, printer, or packaging backend; no test patches a parser
implementation method. The Python cases use the existing `parser` and
`make_module` fixtures in `test_parser_behavior.py`.

The PRs were inspected through the GitHub API. The exact source revisions were:

| PR | Subject | Head examined |
| --- | --- | --- |
| [#326](https://github.com/pybind/pybind11-stubgen/pull/326) | Ignore internal conditional-annotation metadata | `abcf221edcb4d54c0f93ea41ebdae3c963eed700` |
| [#233](https://github.com/pybind/pybind11-stubgen/pull/233) | Handle class introspection failure | `8e53a66d5f7ee45d71a7334ba1908f1f5d2aec1b` |
| [#325](https://github.com/pybind/pybind11-stubgen/pull/325) | Exclude tests from the wheel | `485d22dabdc46dae04e03eb1b7567e8372e319e4` |
| [#311](https://github.com/pybind/pybind11-stubgen/pull/311) | Keep C++ template arguments together | `91bc50e451a50b2400123e8dae1e81c6e0d67310` |
| [#327](https://github.com/pybind/pybind11-stubgen/pull/327) | Print missing positional-only delimiters | `f87f179c578097479bda27aca08c0c768f6fb18a` |

The first four PRs contain no test-file changes. PR #327 includes snapshot updates
but no focused regression test. PR #324 was also inspected and excluded from
this sample because it already adds a fixture and expected outputs.

These are deliberately small case studies, not a random sample of the backlog
or a claim that all native-binding behavior can be tested without compilation.

## Measured incremental test churn

Lines below are Git diff additions, including blank lines. Source changes and
test changes are counted separately. Documentation and experimental run logs
are excluded from the test counts.

| Case | Added test cases | Added test lines | Test files touched | Expected files edited to add the tests | Before and after |
| --- | ---: | ---: | ---: | ---: | --- |
| #326 | 1 | 23 | 1 existing | 0 | 1 failure becomes 1 pass |
| #233 | 2 | 59 | 1 existing | 0 | 1 failure plus 1 passing control becomes 2 passes |
| #325 | 1 | 42 | 1 new | 0 | 1 failure becomes 1 pass |
| #311 | 3 | 37 | 1 existing, experimental branch | 0 | 2 failures become 2 passes, but the passing control regresses |
| #327 | 0 new; 9 existing delimiter cases | 0 | 0 | 0 new on the already-fixed baseline | Upstream: 3 failures; PR: 1 failure; modernized baseline: all pass |

For the three passing cases, `test_parser_behavior.py` gains 82 lines and
`test_packaging.py` contains 42 lines. No new shared test helper or pytest option
was needed. None of the case-study tests compiles C++.

### #326: internal metadata must not become a public field

The test creates a real Python class, explicitly supplies synthetic
`__conditional_annotations__` metadata, and processes its containing module.
It checks both sides of the contract: the internal field disappears, while a
public typed field and method remain.

Before the one-line filter fix, the failed assertion identifies the extra
`__conditional_annotations__: typing.ClassVar[tuple]` field. After the exact PR
change, the same test passes. The production change is one addition in
`parser/mixins/filter.py`; the test adds 23 lines to the existing test module.

This verifies the filtering policy independently of Python version. It does not
claim to establish which interpreter versions create that metadata naturally.

### #233: a real failing descriptor makes the crash reproducible

A short descriptor raises `TypeError` when class introspection accesses it. The
test verifies the diagnostic's exact class context and that a healthy sibling
class is still parsed. A second test makes a member's `__repr__` raise
`TypeError`, ensuring that the catch does not hide failures from later member
parsing.

The historical patch needed a source adaptation: current code uses the lazy,
declaration-ordered `_iter_class_members()` iterator instead of eager
`inspect.getmembers()`. Materializing the iterator inside the `try` preserves
the intended exception boundary and declaration order. Merely wrapping iterator
creation would not catch an exception raised during iteration.

Source churn is two files: `parser/errors.py` gains 11 lines, and
`parser/mixins/parse.py` has 26 additions and 20 removals, mostly from indenting
the existing dispatch loop. Test churn is 59 additions in one existing file.

The tested policy logs the error and retains an empty shell for the broken
class. It does not salvage that class's healthy members, or decide whether
other exception types should also be caught. Those are separate behavior
decisions, not evidence supplied by this test.

### #325: test the built artifact instead of inspecting a configuration string

The package-discovery restriction was already present in `ed8e7ac`; this case
adds its missing automated regression. The test copies the real configuration,
package source, and tests into a temporary directory, builds a real wheel
offline with the current test interpreter, and inspects the ZIP contents.

It requires the library package, `py.typed`, and console entry point to be
present, and rejects every member under `tests/`. Reverting only the discovery
restriction produced 80 unwanted wheel members under `tests/`; restoring it
produced zero. Dependencies and the lockfile were identical in both runs.

The test uses `uv`, already required by the documented runner, and adds no
Python dependency. Direct pytest users need `uv` on `PATH`. A review caught
legacy build products in the original working tree; the temporary copy now
excludes build directories, egg metadata, bytecode, and Ruff caches. The final
test is 42 lines, including that isolation.

### #311: the preservation control rejects the proposed fix

One 37-line parametrized test covers three inputs:

| Annotation in a signature | Required behavior |
| --- | --- |
| `std::pair<std::pair<int, int>, std::pair<int, int>>` | Replace the unsupported annotation with `...`, preserving the argument list |
| `tuple[std::pair<int, int>, str]` | Preserve the two tuple parameters as `tuple[..., str]` |
| `typing.Annotated[int, 0 < 3]` | Preserve the valid Python comparison and the following argument |

The first case exercises function-argument splitting. The second also exercises
generic-parameter splitting: the outer Python brackets already protect the
function argument from its internal commas.

Before the patch, both C++ cases fail and the Python case passes. With the exact
two-line PR patch, both C++ cases pass and the Python case fails. In that last
case, the patch produces `def f(*args, **kwargs) -> None:` instead of preserving
`value` and `count`. Treating every `<` as a delimiter leaves an unmatched stack
when it is a comparison operator. The PR's existing review had already raised
this concern; this test makes it reproducible.

These are controlled docstring inputs processed through a real Python module.
They test parsing of known strings, not whether a particular compiled binding
emits those strings or whether arbitrary C++ syntax is supported.

No revised production fix was invented for this experiment. The tests and exact
PR patch remain on explicit experimental branches:

- `case/pr311-tests`: tests against the previous baseline; two expected failures.
- `case/pr311`: the same tests plus the exact PR patch; one expected failure.

Here "expected failure" describes the experiment's result. The tests use normal
assertions, not `xfail` or suppression. They are intentionally absent from the
passing `regression-case-studies` branch.

## #327: a controlled snapshot-churn comparison

The nine existing printer delimiter cases were run with three implementations:

| Implementation | Passes | Failures |
| --- | ---: | ---: |
| Original upstream printer at `3052d9f` | 6 | 3 |
| That printer plus the exact PR #327 source patch | 8 | 1 |
| Modernized printer at `ed8e7ac` | 9 | 0 |

The remaining PR failure is the transition to variadic arguments:

```python
# Required
def f(x, /, *args): ...

# Produced by the PR
def f(x, *args): ...
```

No additional test code was needed to expose it. The complete modernized
printer test module also passed all 17 cases.

The original PR's 18 snapshot edits were applied to copies of the original
expectations, then resolved through the lossless migration's profile and symlink
mapping. Every shared preimage and postimage had to agree. The exact replay is:

| Logical module | Original snapshot files | Shared files |
| --- | ---: | ---: |
| `classes.pyi` | 4 | 1 |
| `enum.pyi` | 4 | 3 |
| `functions.pyi` | 10 | 6 |
| **Total** | **18** | **10** |

| Exact same edits | Additions | Removals | Total changed lines |
| --- | ---: | ---: | ---: |
| Original snapshots | 90 | 86 | 176 |
| Shared expectations | 46 | 44 | 90 |

This is a counterfactual replay against lossless migration commit `5a7ed32`, not
an 18-to-zero reduction. The previous deliverable already contained the fix and
its expected outputs, so the incremental churn for testing it now is zero.

For completeness, the current baseline also fixes `NativeColor.__format__` in
two enum variants, beyond the PR's snapshot edits. Including those would give
94 changed lines in the ten mapped files. They are excluded from the controlled
176-to-90 comparison.

## Validation of the combined passing branch

The combined branch contains the #233 adaptation, the exact #326 filter fix,
and the #325 packaging regression. Validation used the built distribution and
launched pytest outside the checkout:

- Python 3.10, 3.11, 3.12, and 3.13: **108 passed per interpreter**, with seven
  opt-in native cases intentionally skipped in each fast run.
- Native matrix: **475 passed** across all 11 builds and 13 profiles, with
  expectation updates disabled. Every compiled fixture was reused.
- Ordinary native runs left all tracked files and the Git index unchanged.
- All expected files and native fixture sources remain identical to `ed8e7ac`.
- Pre-commit hooks and the locked dependency consistency check passed.

The new Python behavior tests took about 0.07 seconds per focused pytest run;
the final wheel test body took 0.33 seconds. Complete focused runner invocations
were around one second with cached dependencies. These are observations from
individual local runs, not a controlled performance benchmark. Full-suite
timings from concurrent worktrees should not be subtracted to estimate test cost.

All validation was local on Linux. The #311 and #327 PR variants are intentionally
failing comparisons and are not included in these passing combined totals.

## Reproduce and maintain

From the passing branch:

```bash
python tests/run.py -q -k 'conditional_annotations or introspection_failure or wheel_contains_package'
python tests/run.py -q
python tests/run.py --environment py312-pb30 -m integration
```

Use separate worktrees to inspect the intentionally failing #311 experiments:

```bash
git worktree add ../stubgen-pr311-tests case/pr311-tests
git worktree add ../stubgen-pr311-patch case/pr311
```

In either worktree, run:

```bash
python tests/run.py -q -k docstring_annotations_keep_argument_boundaries
```

The case-study download includes raw commands, logs, source patches, wheel member
lists, and the snapshot mapping in a `case-study-evidence` directory alongside
the repository.

The practical contribution rule supported by these experiments is to start a
small bug fix with a local behavior assertion and a preservation case. Use a
native fixture when the binding's runtime behavior itself is in question. A
change to an already-covered output contract still needs its integration
expectations reviewed; sharing reduces repeated copies but preserves meaningful
version differences.
