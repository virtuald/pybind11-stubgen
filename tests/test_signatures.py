"""Signature contracts independent of any native fixture or formatter."""

import ast

import pytest

from pybind11_stubgen.printer import Printer
from pybind11_stubgen.structs import Identifier


@pytest.mark.parametrize(
    "signature",
    [
        "f(x: int, /) -> int",
        "f(x: int, /, *args) -> int",
        "f(x: int, /, **kwargs) -> int",
        "f(x: int, /, y: int, *, flag: bool = False) -> int",
    ],
)
def test_docstring_signatures_preserve_positional_only_arguments(parser, signature):
    (function,) = parser.parse_function_docstring(Identifier("f"), [signature])

    assert function.args[0].pos_only
    source = "\n".join(Printer(invalid_expr_as_ellipses=True).print_function(function))
    parsed = ast.parse(source).body[0]
    assert [arg.arg for arg in parsed.args.posonlyargs] == ["x"]
