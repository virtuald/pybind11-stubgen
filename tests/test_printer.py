"""Small, hand-authored expectations for the syntax the printer promises."""

import ast

import pytest

from pybind11_stubgen.printer import Printer
from pybind11_stubgen.structs import (
    Alias,
    Argument,
    Class,
    Docstring,
    Function,
    Identifier,
    Module,
    QualifiedName,
    Value,
)


@pytest.mark.parametrize(
    ("arguments", "signature"),
    [
        pytest.param([], "def f():", id="no-arguments"),
        pytest.param([Argument(Identifier("x"))], "def f(x):", id="ordinary"),
        pytest.param(
            [Argument(Identifier("x"), pos_only=True)],
            "def f(x, /):",
            id="terminal-positional-only",
        ),
        pytest.param(
            [
                Argument(Identifier("x"), pos_only=True),
                Argument(Identifier("y"), pos_only=True),
            ],
            "def f(x, y, /):",
            id="all-positional-only",
        ),
        pytest.param(
            [Argument(Identifier("x"), pos_only=True), Argument(Identifier("y"))],
            "def f(x, /, y):",
            id="positional-before-ordinary",
        ),
        pytest.param(
            [
                Argument(Identifier("x"), pos_only=True),
                Argument(Identifier("args"), variadic=True),
            ],
            "def f(x, /, *args):",
            id="positional-before-varargs",
        ),
        pytest.param(
            [
                Argument(Identifier("x"), pos_only=True),
                Argument(Identifier("kwargs"), kw_variadic=True),
            ],
            "def f(x, /, **kwargs):",
            id="positional-before-kwargs",
        ),
        pytest.param(
            [
                Argument(Identifier("x"), pos_only=True),
                Argument(Identifier("flag"), kw_only=True),
            ],
            "def f(x, /, *, flag):",
            id="positional-before-keyword-only",
        ),
        pytest.param(
            [
                Argument(Identifier("x"), pos_only=True),
                Argument(Identifier("y")),
                Argument(Identifier("args"), variadic=True),
                Argument(Identifier("flag"), kw_only=True),
                Argument(Identifier("kwargs"), kw_variadic=True),
            ],
            "def f(x, /, y, *args, flag, **kwargs):",
            id="mixed-argument-kinds",
        ),
    ],
)
def test_argument_delimiters(arguments, signature):
    function = Function(name=Identifier("f"), args=arguments)
    lines = Printer(invalid_expr_as_ellipses=True).print_function(function)

    assert lines == [signature, "    ..."]
    ast.parse("\n".join(lines))


@pytest.mark.parametrize(
    "doc",
    [
        pytest.param(r"The angle is \theta.", id="backslash"),
        pytest.param('Contains """triple quotes""".', id="triple-quotes"),
        pytest.param("Units: rad²/m² and rad⁻¹.", id="unicode"),
        pytest.param("\nLeading newline.", id="leading-newline"),
    ],
)
def test_docstrings_remain_valid_python_and_preserve_content(doc):
    function = Function(name=Identifier("f"), doc=Docstring(doc))
    source = "\n".join(Printer(invalid_expr_as_ellipses=True).print_function(function))

    parsed = ast.parse(source)
    assert ast.get_docstring(parsed.body[0]) == doc.lstrip("\n")


def test_classes_precede_runtime_references_and_derived_classes():
    classes = [
        Class(
            name=Identifier("Container"),
            aliases=[Alias(Identifier("Iterator"), QualifiedName.from_str("Iter"))],
        ),
        Class(name=Identifier("Iter"), bases=[QualifiedName.from_str("Base")]),
        Class(name=Identifier("Base")),
    ]
    module = Module(name=Identifier("example"), classes=classes)
    source = "\n".join(Printer(invalid_expr_as_ellipses=True).print_module(module))

    namespace = {}
    exec(source, namespace)
    assert issubclass(namespace["Iter"], namespace["Base"])
    assert namespace["Container"].Iterator is namespace["Iter"]


def test_nested_base_classes_precede_their_derived_classes():
    outer = Class(
        name=Identifier("Outer"),
        classes=[
            Class(name=Identifier("Derived"), bases=[QualifiedName.from_str("Base")]),
            Class(name=Identifier("Base")),
        ],
    )
    source = "\n".join(Printer(invalid_expr_as_ellipses=True).print_class(outer))

    namespace = {}
    exec(source, namespace)
    assert issubclass(namespace["Outer"].Derived, namespace["Outer"].Base)


@pytest.mark.parametrize(
    ("safe", "expected"),
    [(False, "def f(x = ...):"), (True, "def f(x = Factory(1)):")],
)
def test_unsafe_default_values_are_not_printed_as_code(safe, expected):
    function = Function(
        name=Identifier("f"),
        args=[Argument(Identifier("x"), default=Value("Factory(1)", safe))],
    )

    assert Printer(invalid_expr_as_ellipses=True).print_function(function) == [
        expected,
        "    ...",
    ]
