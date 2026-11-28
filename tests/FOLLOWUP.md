# Testing follow-up after the PR case studies

This revision starts from `regression-case-studies` at `ecd5f0c` and carries the
lessons from those experiments into the testing infrastructure. The previous
delivery branches remain available. No production generator code, dependency
versions, native fixture sources, or expected snapshot bytes change in this
follow-up.

## Implemented changes

### Check the selected distribution artifact

`tests/run.py --wheel PATH` exposes the resolved artifact to the packaging test
through `STUBGEN_TEST_WHEEL`. The test opens that exact wheel. A source-mode run
clears any inherited selection and retains the temporary, offline build using
the locked backend. Both modes check the production package, typing marker,
console entry point, and absence of a `tests/` namespace.

The end-to-end experiment supplied an installable wheel containing
`tests/installed_wheel_sentinel.py` while leaving the checkout correct. The old
test passed by building a different wheel from source; the revised test failed
on the sentinel inside the supplied wheel. A clean supplied wheel passed even
with a stale polluted-wheel environment variable, and source mode correctly
cleared that variable and built its own passing wheel. The polluted artifact's
`RECORD` includes the sentinel's hash and size, so this is a content rejection
after successful installation.

### Make contextual parser tests convenient

Shared fixtures in `conftest.py` provide `make_module`, `make_parser`, `parser`,
and `parse_module`. Module parsing uses the actual CLI parser factory, derives
the module's qualified name, calls `handle_module`, finalizes, and returns the
ordinary result objects. Explicit parser sessions remain available; the test
for imports leaking across modules still uses one instance for both modules.

Synthetic source is compiled with `dont_inherit=True`. Moving its execution
into `conftest.py` otherwise made it inherit that file's future-annotations
flag; existing tests caught the resulting change in annotation semantics.

The passing Python-comparison control from PR #311 is now an ordinary test. It
checks annotations, argument boundaries, the default value, the typing import,
absence of diagnostics, and the exact printed signature. Unresolved C++ cases
remain on their experimental branches. Diagnostic regressions use complete
captured records instead of searching an undifferentiated log string.

The [testing guide](README.md) includes a copyable contextual-parser example
and a recipe for pairing a reproducer with nearby behavior the fix must preserve.

### Explain the scope of shared expectation updates

After an explicit successful update, the report lists each changed shared file,
its logical generated paths, every consuming profile, and diagnostic cases
where applicable. It then prints deduplicated environment names and native-test
commands. A build serving annotated and TypeVar profiles appears once in the
command list. Diagnostics follow the harness's one-run-per-environment behavior.

The pure reporting helper neither reads nor writes files. Four new harness
tests cover shared paths and aliases, deterministic deduplication across files,
diagnostic consumers, and unmapped expectations. Existing comparison and
transactional-update rules are retained.

## Branches and review boundaries

`testing-followup` continues the previous delivery history with separate
commits for parser-test authoring, exact-wheel selection, impact reporting,
and documentation.

`review-series` presents the same final tracked tree as a cleaner upstream
review sequence. It reuses the lossless migration checkpoint, then separates
the final harness from every production correction. The packaging restriction
has its own regression and commit; each parser/printer correction brings its
own tests and only the relevant semantic snapshot changes.

| Review stage | Full fast suite at that stage |
| --- | ---: |
| Shared expectations and final harness | 36 passed |
| Package-discovery restriction and packaging test | 37 passed |
| Positional-only printer boundaries | 58 passed |
| Positional-only Python introspection | 64 passed |
| Escaped-quote scanning | 71 passed |
| Other parser, CLI, writer, and typing-consumer contracts | 110 passed |
| Class-introspection failure handling (#233) | 112 passed |
| Conditional-annotation metadata filtering (#326) | 113 passed |

Each stage skipped seven native-only placeholders. These intermediate checks
used Python 3.12 and explicitly verified that imports came from the review
worktree. They are fast-suite results, separate from the native validation of
the completed implementation.

All 403 resolved snapshot paths, diagnostics, and expectation metadata remain
byte-identical to the lossless checkpoint in the infrastructure stage. Its
production source and setuptools configuration are unchanged too. The printer
commit changes ten native expectation files; the introspection commit adds
the pure-Python change and the two `NativeColor.__format__` changes. Final tree
equality can be checked directly:

```bash
git diff --exit-code testing-followup review-series
git log --reverse --oneline 3052d9f..review-series
```

`tests-modernization` and `regression-case-studies` retain the previous delivery
states. The `case/pr311-tests` and `case/pr311` branches retain their intentionally
failing experiments; they are not part of the default passing suite.

## Completed validation

A normal isolated `uv build --offline` produced the source distribution and
wheel. The complete fast suite then ran through `tests/run.py --wheel` on Python
3.10.22, 3.11.18, 3.12.16, and 3.13.18: **113 passed and seven native-only skips
per interpreter**, with no failures or errors. Post-run probes from each work
directory verified imports from that environment's installed wheel.

The wheel used for this validation has SHA-256:

```text
c24eb10c0e52e5f79d4d5d4d676d83c719ad221fc2e50ff2d8e7734e9abf16fe
```

The completed native harness passed **475 tests across 11 environments and all
13 compatibility profiles**, with no failures or skips. These checks installed
the new wheel and ran pytest directly against the previously compiled fixtures.
Each fixture's recorded fingerprint was verified against the current inputs
with only the old runner bytes substituted; all recorded stamps remained
unchanged. The runner hashes its own source conservatively, so the new runner
would rebuild these older caches once. This validation did not recompile native
fixtures or rewrite their provenance stamps.

An end-to-end update probe deliberately perturbed the shared pybind11-3 classes
expectation in an isolated repository copy. The actual pytest session-finish
hook restored it and reported exactly five consuming profiles with four
deduplicated environment commands. The selected module test passed. All 70
expected files in the main checkout and its logical Git index remained unchanged
through the native and update-probe checks.

All five pre-commit hooks and `uv lock --check` passed. No hook changed a file.
Validation is local on Linux; hosted CI and publishing were not invoked.

## Reproduce the normal workflows

```bash
python tests/run.py -- -q
python tests/run.py -- -k python_comparison
python tests/run.py --environment py312-pb30 -- -m integration
```

To inspect a built distribution as well as run its behavior tests:

```bash
uv build
python tests/run.py --wheel dist/pybind11_stubgen-3.0.0-py3-none-any.whl -- -q
```

The downloadable repository archive also contains the validation logs and
command records in a separate `followup-evidence` directory alongside the repo.
