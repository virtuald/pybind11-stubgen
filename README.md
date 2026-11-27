[![pypi](https://img.shields.io/pypi/v/pybind11-stubgen.svg?logo=PyPI&logoColor=white)](https://pypi.org/project/pybind11-stubgen/)

About
-----

Static analysis tools and IDE usually struggle to understand python binary extensions.
`pybind11-stubgen` generates [stubs](https://peps.python.org/pep-0561/) for python extensions to make them less opaque.

While the CLI tool includes tweaks to target modules compiled specifically
with [pybind11](https://github.com/pybind/pybind11) but it should work well with modules built with other libraries.

```bash
# Install
pip install pybind11-stubgen

# Generate stubs for numpy
pybind11-stubgen numpy
```

Usage
-----

```
pybind11-stubgen [-h]
                 [-o OUTPUT_DIR]
                 [--root-suffix ROOT_SUFFIX]
                 [--ignore-invalid-expressions REGEX]
                 [--ignore-invalid-identifiers REGEX]
                 [--ignore-unresolved-names REGEX]
                 [--ignore-all-errors]
                 [--enum-class-locations REGEX:LOC]
                 [--numpy-array-wrap-with-annotated|
                  --numpy-array-use-type-var|
                  --numpy-array-remove-parameters]
                 [--print-invalid-expressions-as-is]
                 [--print-value-comments]
                 [--print-safe-value-reprs REGEX]
                 [--exit-code]
                 [--stub-extension EXT]
                 MODULE_NAME [MODULE_NAMES ...]
```

Contributing
------------

Run the fast behavior and typing tests with [uv](https://docs.astral.sh/uv/):

```bash
python tests/run.py
```

The fast suite does not build C++. To test a real pybind11 extension, select a
compatibility environment; the runner installs its locked dependencies and builds
the demo once:

```bash
python tests/run.py --environment py312-pb30
```

Tests compare temporary output with the expectations in your working tree. They
do not overwrite expectations or stage changes. See the [testing guide](tests/README.md)
for focused runs, compatibility profiles, explicit expectation updates, and
instructions for adding regression tests.

To enable the repository hooks locally:

```bash
uv sync
uv run pre-commit install
```
