"""The writer's contract is an exact file tree, independent of Git state."""

from pathlib import Path

import pytest

from pybind11_stubgen import to_output_and_subdir
from pybind11_stubgen.printer import Printer
from pybind11_stubgen.structs import Identifier, Module
from pybind11_stubgen.writer import Writer


@pytest.mark.parametrize("extension", ["pyi", "py"])
@pytest.mark.parametrize(
    ("module", "subdir", "expected"),
    [
        pytest.param(Module(Identifier("single")), None, {"single.EXT"}, id="module"),
        pytest.param(
            Module(Identifier("empty_package"), is_package=True),
            None,
            {"empty_package/__init__.EXT"},
            id="empty-package",
        ),
        pytest.param(
            Module(
                Identifier("parent"),
                sub_modules=[
                    Module(Identifier("child")),
                    Module(Identifier("nested"), is_package=True),
                ],
            ),
            None,
            {"parent/__init__.EXT", "parent/child.EXT", "parent/nested/__init__.EXT"},
            id="nested-module-and-package",
        ),
        pytest.param(
            Module(Identifier("single")),
            Path("single-stubs"),
            {"single-stubs/__init__.EXT"},
            id="explicit-root-directory",
        ),
    ],
)
def test_writer_creates_exact_module_and_package_manifest(
    tmp_path, extension, module, subdir, expected
):
    Writer(stub_ext=extension).write_module(
        module, Printer(invalid_expr_as_ellipses=True), to=tmp_path, sub_dir=subdir
    )

    actual = {
        path.relative_to(tmp_path).as_posix()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    assert actual == {path.replace("EXT", extension) for path in expected}


@pytest.mark.parametrize(
    ("name", "suffix", "expected_dir", "expected_subdir"),
    [
        ("example", None, "out", None),
        ("example.child", None, "out/example", None),
        ("example", "-stubs", "out", "example-stubs"),
        ("example.child", "-stubs", "out/example-stubs", None),
        ("example.child.leaf", "-stubs", "out/example-stubs/child", None),
    ],
)
def test_root_suffix_changes_only_the_top_level_directory(
    name, suffix, expected_dir, expected_subdir
):
    directory, subdir = to_output_and_subdir("out", name, suffix)

    assert directory == Path(expected_dir)
    assert subdir == (Path(expected_subdir) if expected_subdir is not None else None)
