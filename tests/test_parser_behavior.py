"""Exercise the configured parser with small importable Python modules."""

import logging

import pytest

from pybind11_stubgen.printer import Printer
from pybind11_stubgen.structs import Import, QualifiedName


def test_local_types_are_shortened_inside_nested_annotations(parse_module, make_module):
    module = make_module(
        "_stubgen_local_types",
        """
class Token:
    pass

def choose(tokens: "list[_stubgen_local_types.Token]") -> "_stubgen_local_types.Token":
    pass

OtherToken = Token
""",
    )

    result = parse_module(module)

    (function,) = result.functions
    assert str(function.args[0].annotation) == "list[Token]"
    assert str(function.returns) == "Token"
    assert [(alias.name, str(alias.origin)) for alias in result.aliases] == [
        ("OtherToken", "Token")
    ]
    assert all(str(imp.origin) != module.__name__ for imp in result.imports)


def test_annotation_imports_do_not_leak_between_modules(parser, make_module):
    first = make_module(
        "_stubgen_first", 'def f(value: "datetime.date") -> "datetime.date": pass'
    )
    second = make_module("_stubgen_second", "def f(value: int) -> int: pass")

    first_result = parser.handle_module(QualifiedName.from_str(first.__name__), first)
    second_result = parser.handle_module(
        QualifiedName.from_str(second.__name__), second
    )
    parser.finalize()

    date_import = Import(name=None, origin=QualifiedName.from_str("datetime"))
    assert date_import in first_result.imports
    assert date_import not in second_result.imports
    assert str(second_result.functions[0].returns) == "int"


def test_generic_python_callable_exercises_pybind_docstring_path(
    parse_module, make_module
):
    module = make_module("_stubgen_docstring", "def f(*args, **kwargs): pass")
    module.f.__doc__ = "f(value: int, /) -> str\n\nConvert a number."

    result = parse_module(module)

    (function,) = result.functions
    assert [(arg.name, arg.pos_only) for arg in function.args] == [("value", True)]
    assert str(function.returns) == "str"
    assert function.doc == "Convert a number."


def test_docstring_python_comparison_preserves_argument_boundaries(
    parse_module, make_module, caplog
):
    module = make_module("_stubgen_python_comparison", "def f(*args, **kwargs): pass")
    module.f.__doc__ = "f(value: typing.Annotated[int, 0 < 3], count: int = 2) -> None"

    with caplog.at_level(logging.WARNING, logger="pybind11_stubgen"):
        result = parse_module(module)

    (function,) = result.functions
    assert [(arg.name, str(arg.annotation)) for arg in function.args] == [
        ("value", "typing.Annotated[int, 0 < 3]"),
        ("count", "int"),
    ]
    assert function.args[1].default.repr == "2"
    assert Import(name=None, origin=QualifiedName.from_str("typing")) in result.imports
    assert caplog.record_tuples == []
    assert Printer(invalid_expr_as_ellipses=True).print_function(function) == [
        "def f(value: typing.Annotated[int, 0 < 3], count: int = 2) -> None:",
        "    ...",
    ]


@pytest.mark.parametrize(
    ("body", "as_field"),
    [
        pytest.param(
            """
    @property
    def value(self) -> int: pass
    @value.setter
    def value(self, value: int): pass
""",
            True,
            id="matching-readwrite-property-becomes-field",
        ),
        pytest.param(
            """
    @property
    def value(self) -> int: pass
""",
            False,
            id="readonly-property-stays-property",
        ),
        pytest.param(
            """
    @property
    def value(self) -> int: pass
    @value.setter
    def value(self, value: str): pass
""",
            False,
            id="different-setter-type-stays-property",
        ),
        pytest.param(
            '''
    @property
    def value(self) -> int:
        """The measured value."""
    @value.setter
    def value(self, value: int): pass
''',
            False,
            id="documented-property-keeps-documentation",
        ),
    ],
)
def test_property_conversion_preserves_readonly_types_and_docs(
    parse_module, make_module, body, as_field
):
    module = make_module("_stubgen_properties", "class Example:\n" + body)

    result = parse_module(module)

    (cls,) = result.classes
    value_fields = [field for field in cls.fields if field.attribute.name == "value"]
    value_properties = [prop for prop in cls.properties if prop.name == "value"]
    assert bool(value_fields) is as_field
    assert bool(value_properties) is not as_field
    if as_field:
        assert str(value_fields[0].attribute.annotation) == "int"
    else:
        assert str(value_properties[0].getter.returns) == "int"
    if "The measured value." in body:
        lines = Printer(invalid_expr_as_ellipses=True).print_class(cls)
        assert sum("The measured value." in line for line in lines) == 1


def test_unterminated_annotation_reports_an_error_in_its_function_context(
    parse_module, make_module, caplog
):
    module = make_module("_stubgen_invalid", "def broken(value): pass")
    module.broken.__annotations__["value"] = '"unterminated'

    with caplog.at_level(logging.ERROR, logger="pybind11_stubgen"):
        result = parse_module(module)

    assert caplog.record_tuples == [
        (
            "pybind11_stubgen",
            logging.ERROR,
            "In _stubgen_invalid.broken : Invalid expression '\"unterminated'",
        )
    ]
    assert Printer(invalid_expr_as_ellipses=True).print_function(
        result.functions[0]
    ) == [
        "def broken(value: ...):",
        "    ...",
    ]


def test_introspection_failure_reports_error_and_keeps_other_classes(
    parse_module, make_module, caplog
):
    module = make_module(
        "_stubgen_inspection",
        """
class _Descriptor:
    def __get__(self, instance, owner):
        raise TypeError("descriptor exploded")

class Broken:
    value = _Descriptor()

class Healthy:
    answer = 42
""",
    )

    with caplog.at_level(logging.ERROR, logger="pybind11_stubgen"):
        result = parse_module(module)

    classes = {cls.name: cls for cls in result.classes}
    assert "Broken" in classes
    answer = next(
        field.attribute
        for field in classes["Healthy"].fields
        if field.attribute.name == "answer"
    )
    assert answer.value.repr == "42"
    assert caplog.record_tuples == [
        (
            "pybind11_stubgen",
            logging.ERROR,
            "In _stubgen_inspection.Broken : Can't get members of type "
            "<class '_stubgen_inspection.Broken'> at _stubgen_inspection.Broken: "
            "descriptor exploded",
        )
    ]


def test_introspection_failure_handler_does_not_swallow_member_parsing_errors(
    parse_module, make_module
):
    module = make_module(
        "_stubgen_member_error",
        """
class _BadRepr:
    def __repr__(self):
        raise TypeError("repr exploded")

class Container:
    value = _BadRepr()
""",
    )

    with pytest.raises(TypeError, match="repr exploded"):
        parse_module(module)
