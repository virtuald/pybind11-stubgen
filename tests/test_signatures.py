"""Signature contracts independent of any native fixture or formatter."""

import ast
import functools

import pytest

from pybind11_stubgen.printer import Printer
from pybind11_stubgen.structs import Identifier, QualifiedName


@pytest.mark.parametrize(
    ("parameters", "expected_kinds"),
    [
        pytest.param("x", [("x", False, False, False, False)], id="ordinary"),
        pytest.param("x, /", [("x", True, False, False, False)], id="positional-only"),
        pytest.param(
            "x, /, y, *, flag=False",
            [
                ("x", True, False, False, False),
                ("y", False, False, False, False),
                ("flag", False, True, False, False),
            ],
            id="positional-and-keyword-only",
        ),
        pytest.param(
            "x, /, *args, flag=False, **kwargs",
            [
                ("x", True, False, False, False),
                ("args", False, False, True, False),
                ("flag", False, True, False, False),
                ("kwargs", False, False, False, True),
            ],
            id="variadic-and-keyword-only",
        ),
    ],
)
def test_python_introspection_preserves_argument_kinds(
    parser, parameters, expected_kinds
):
    namespace = {"__name__": "example"}
    exec(f"def f({parameters}): pass", namespace)

    (function,) = parser.handle_function(
        QualifiedName.from_str("example.f"), namespace["f"]
    )

    assert [
        (arg.name, arg.pos_only, arg.kw_only, arg.variadic, arg.kw_variadic)
        for arg in function.args
    ] == expected_kinds


def test_bound_methods_keep_the_receiver_argument(parser):
    class Example:
        @classmethod
        def f(cls, x, /, *, flag=False):
            pass

    (function,) = parser.handle_function(
        QualifiedName.from_str("example.Example.f"), Example.f
    )

    assert [(arg.name, arg.pos_only) for arg in function.args] == [
        ("cls", True),
        ("x", True),
        ("flag", False),
    ]


def test_argument_kinds_follow_the_callable_not_its_wrapped_function(parser):
    def original(x, /):
        return x

    @functools.wraps(original)
    def wrapper(x):
        return original(x)

    (function,) = parser.handle_function(
        QualifiedName.from_str("example.wrapper"), wrapper
    )

    assert wrapper(x=1) == 1
    assert [(arg.name, arg.pos_only) for arg in function.args] == [("x", False)]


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


def test_overload_signatures_keep_their_order_and_own_docstrings(parser):
    functions = parser.parse_function_docstring(
        Identifier("convert"),
        [
            "convert(*args, **kwargs)",
            "Overloaded function.",
            "",
            "1. convert(value: int) -> str",
            "",
            "Convert an integer.",
            "",
            "2. convert(value: str) -> int",
            "",
            "Convert text.",
        ],
    )

    assert [str(func.args[0].annotation) for func in functions] == ["int", "str"]
    assert [str(func.returns) for func in functions] == ["str", "int"]
    assert [func.doc for func in functions] == ["Convert an integer.", "Convert text."]
    assert [func.decorators for func in functions] == [
        ["typing.overload"],
        ["typing.overload"],
    ]


@pytest.mark.parametrize(
    ("arguments", "expected_defaults"),
    [
        pytest.param(
            'text: str = "a,b", count: int = 2', ['"a,b"', "2"], id="quoted-comma"
        ),
        pytest.param(
            "items: list[tuple[int, int]] = [(1, 2), (3, 4)], flag: bool = False",
            ["[(1, 2), (3, 4)]", "False"],
            id="nested-containers",
        ),
        pytest.param(
            r'text: str = "a[\"b,c\"]", count: int = 2',
            [r'"a[\"b,c\"]"', "2"],
            id="escaped-quotes-and-brackets",
        ),
        pytest.param(
            r'text: str = "a\\\"b,c", count: int = 2',
            [r'"a\\\"b,c"', "2"],
            id="odd-backslashes-before-quote",
        ),
        pytest.param(
            r'text: str = "a\\", count: int = 2',
            [r'"a\\"', "2"],
            id="even-backslashes-before-closing-quote",
        ),
        pytest.param(
            r'text: str = "a\\\\", count: int = 2',
            [r'"a\\\\"', "2"],
            id="four-backslashes-before-closing-quote",
        ),
    ],
)
def test_default_expressions_are_not_split_at_nested_delimiters(
    parser, arguments, expected_defaults
):
    parsed = parser.parse_args_str(arguments)

    assert [arg.default.repr for arg in parsed] == expected_defaults
    assert all(arg.default.is_print_safe for arg in parsed)
