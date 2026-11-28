# Testing infrastructure migration

This note records the scope and verification of the testing overhaul based on
upstream commit `3052d9fa9ae6f689776b677e09e98974267eb915`. For everyday commands,
see [the testing guide](README.md).

## Original implementation history

The `tests-modernization` branch retains the original implementation history:

1. `5a7ed32` adds shared expectations and a migration record. The original
   expectation trees still exist in that commit, so the mapping can be checked
   against the original files directly.
2. `8143a93` installs the pytest harness, reproducible environment runner, CI
   configuration, and contributor guide, then removes the duplicated trees and
   shell comparison scripts. Expected stub contents are still unchanged. This
   commit also restricts package discovery, changing distribution contents;
   that correction is separated from the harness in the later review series.
3. `7266c5e` adds focused behavior and typing-consumer tests, corrects three
   parser/printer defects, and updates only the expectations affected by those
   corrections.

Subsequent commits isolate snapshot formatting from ordinary pre-commit hooks
and record the completed validation. Review the full series with:

```bash
git log --reverse --oneline 3052d9f..tests-modernization
git diff --stat 3052d9f..tests-modernization
```

The [follow-up](FOLLOWUP.md) provides a `review-series` branch that separates
infrastructure, the packaging fix and its regression, and individual generator
fixes with their tests and intentional expectation changes. Its final tracked
tree is identical to `testing-followup`; the previous delivery branches remain
available for comparison.

## What was preserved and simplified

| Measure | Before | After |
| --- | --- | --- |
| Stored regular `.pyi` expectation files | 310 | 59 shared files |
| Compatibility profiles | 13 | 13 |
| Logical generated paths checked per profile | 31 | 31 |
| Distinct native build environments | Repeated configuration across scripts and CI | 11 entries in one manifest |
| Default workflow | Native build and broad tree comparisons | Focused Python tests, without a C++ build |
| Snapshot update | Shell scripts rewrote references and staged them | Explicit selected-profile update; no staging |
| Failures | Whole-tree diff and shell status | Per-module pytest cases with raw output, status, paths, and diffs |

The lossless migration compared all 403 profile/path references byte-for-byte,
including the complete output path sets. Diagnostic expectations were also
preserved byte-for-byte. The historical digests in
[`expected/migration.json`](expected/migration.json) describe that initial state;
they are not a requirement that future bug fixes reproduce old behavior.

Sharing applies only to identical expectations. Meaningful Python, pybind11, and
NumPy rendering differences remain explicit named variants. Every profile has
an exact mapping; the harness does not infer a nearest supported version.

## Behavior corrections exposed by the focused tests

Three small production fixes accompany the tests:

- Python introspection now retains positional-only argument information.
- The printer emits `/` after the final positional-only argument, including
  when that argument ends the signature or precedes variadic arguments.
- Signature parsing skips escaped characters when locating the end of a quoted
  default expression.

Exactly 11 shared `.pyi` files changed after the mechanical migration. Their
only semantic differences are positional-only argument markers. Each candidate
was compared across every consuming profile before acceptance, followed by a
complete native run with expectation updates disabled. Raw printer and parser
tests explain the intended behavior independently of formatted snapshots.

## Verification completed

The implementation was exercised locally on Linux against a built wheel, with
pytest launched outside the source checkout:

| Check | Result |
| --- | --- |
| Fast suite on Python 3.10, 3.11, 3.12, and 3.13 | 104 passed per interpreter; 7 native-only cases intentionally skipped |
| Native compatibility matrix | 475 passed across 11 builds and 13 snapshot profiles |
| Gemmi 0.7.5 downstream smoke | All 20 CLI invocations exited successfully, five per interpreter |
| Contributor hooks and dependency lock | All five pre-commit hooks passed; `uv lock --check` passed |
| Ordinary native run side effects | All tracked files and the Git index remained unchanged |
| Shared snapshot migration | All 403 original profile/path references matched exactly |

The fast suite includes 32 tests of the snapshot harness itself. Those tests
exercise failed commands, missing and extra paths, profile selection, complete
diagnostic records, update conflicts, CI update rejection, and safe update
completion. The other 72 tests cover parsing, printing, writing, CLI behavior,
and positive and negative mypy consumers.

These results describe local validation. Hosted GitHub Actions and publishing
were not invoked. Native compilation was verified on Linux; this change does
not establish a macOS or Windows compatibility guarantee.

## Intended maintenance workflow

Start a behavior change with a short test explaining the rule. Run the fast
suite, then the relevant native environment and modules. Inspect the raw output
and focused diffs before updating an explicitly selected profile. Review any
shared consumers reported by the updater and run those environments before
accepting the change.

Keep dependency and formatter upgrades separate from generator changes when
practical. The pinned formatter is part of the snapshot contract; pre-commit
must not independently rewrite those files under different settings.
