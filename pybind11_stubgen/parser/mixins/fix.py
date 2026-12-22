from __future__ import annotations

import builtins
import importlib
import inspect
import re
import types
from dataclasses import dataclass
from logging import getLogger
from typing import Any, Callable, TypeVar

from pybind11_stubgen.parser.errors import (
    InvalidExpressionError,
    NameResolutionError,
    ParserError,
)
from pybind11_stubgen.parser.interface import IParser
from pybind11_stubgen.structs import (
    Alias,
    Annotation,
    Argument,
    Attribute,
    Class,
    Docstring,
    Field,
    Function,
    Identifier,
    Import,
    InvalidExpression,
    Method,
    Module,
    Property,
    QualifiedName,
    ResolvedType,
    TypeVar_,
    Value,
)
from pybind11_stubgen.typing_ext import DynamicSize, FixedSize

logger = getLogger("pybind11_stubgen")

T = TypeVar("T")


class RemoveSelfAnnotation(IParser):
    __any_t_name = QualifiedName.from_str("Any")
    __typing_any_t_name = QualifiedName.from_str("typing.Any")

    def handle_method(self, path: QualifiedName, method: Any) -> list[Method]:
        methods = super().handle_method(path, method)
        for method in methods:
            self._remove_self_arg_annotation(path, method.function)
        return methods

    def handle_property(self, path: QualifiedName, prop: Any) -> Property | None:
        prop = super().handle_property(path, prop)
        if prop is not None:
            if prop.getter is not None:
                self._remove_self_arg_annotation(path, prop.getter)
            if prop.setter is not None:
                self._remove_self_arg_annotation(path, prop.setter)

        return prop

    def _remove_self_arg_annotation(self, path: QualifiedName, func: Function) -> None:
        if len(func.args) == 0:
            return
        fully_qualified_class_name = QualifiedName(path[:-1])  # remove the method name
        first_arg = func.args[0]
        if (
            first_arg.name == "self"
            and isinstance(first_arg.annotation, ResolvedType)
            and not first_arg.annotation.parameters
            and (
                first_arg.annotation.name
                in {
                    self.__any_t_name,
                    self.__typing_any_t_name,
                    fully_qualified_class_name,
                    fully_qualified_class_name[-len(first_arg.annotation.name) :],
                }
            )
        ):
            first_arg.annotation = None


class FixMissingImports(IParser):
    def __init__(self):
        super().__init__()
        self.__extra_imports: set[Import] = set()
        self.__current_module: types.ModuleType | None = None
        self.__current_class: type | None = None
        self.__local_types: set[str] = set()

    def handle_alias(self, path: QualifiedName, origin: Any) -> Alias | None:
        result = super().handle_alias(path, origin)
        if result is None:
            return None
        self._add_import(result.origin)
        return result

    def handle_attribute(self, path: QualifiedName, attr: Any) -> Attribute | None:
        result = super().handle_attribute(path, attr)
        if result is None:
            return None
        if isinstance(result.annotation, ResolvedType):
            self._add_import(result.annotation.name)
        return result

    def handle_class(self, path: QualifiedName, class_: type) -> Class | None:
        old_class = self.__current_class
        self.__current_class = class_
        result = super().handle_class(path, class_)
        self.__current_class = old_class
        return result

    def handle_import(self, path: QualifiedName, origin: Any) -> Import | None:
        result = super().handle_import(path, origin)
        if result is None:
            return None
        self.__extra_imports.add(result)
        return result

    def handle_module(
        self, path: QualifiedName, module: types.ModuleType
    ) -> Module | None:
        old_imports = self.__extra_imports
        old_module = self.__current_module
        self.__extra_imports = set()
        self.__current_module = module
        result = super().handle_module(path, module)
        if result is not None:
            result.imports |= self.__extra_imports
        self.__extra_imports = old_imports
        self.__current_module = old_module
        return result

    def handle_type(self, type_: type) -> QualifiedName:
        result = super().handle_type(type_)
        if not inspect.ismodule(type_):
            self._add_import(result)
        return result

    def handle_value(self, value: Any) -> Value:
        result = super().handle_value(value)
        if inspect.isroutine(value) and result.is_print_safe:
            self._add_import(QualifiedName.from_str(result.repr))
        return result

    def call_with_local_types(self, parameters: list[str], func: Callable[[], T]) -> T:
        original_local_types = self.__local_types.copy()
        self.__local_types.update(parameters)
        result = super().call_with_local_types(parameters, func)
        self.__local_types = original_local_types
        return result

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)
        if isinstance(result, ResolvedType):
            self._add_import(result.name)
        return result

    def _add_import(self, name: QualifiedName) -> None:
        if len(name) == 0:
            return
        if len(name) == 1 and (len(name[0]) == 0 or name[0] in self.__local_types):
            return
        if hasattr(builtins, name[0]):
            return
        if self.__current_class is not None and hasattr(self.__current_class, name[0]):
            return
        if self.__current_module is not None and hasattr(
            self.__current_module, name[0]
        ):
            return
        module_name = self._get_parent_module(name)
        if module_name is None:
            self.report_error(NameResolutionError(name))
            return
        self.__extra_imports.add(Import(name=None, origin=module_name))

    def _get_parent_module(self, name: QualifiedName) -> QualifiedName | None:
        parent = name.parent
        while len(parent) != 0:
            if self._is_module(parent):
                if not self._is_accessible(name, from_module=parent):
                    return None
                return parent
            parent = parent.parent
        return None

    def _is_module(self, name: QualifiedName):
        try:
            return importlib.import_module(str(name)) is not None
        except ModuleNotFoundError:
            return False

    def _is_accessible(self, name: QualifiedName, from_module: QualifiedName) -> bool:
        try:
            parent = importlib.import_module(str(from_module))
        except ModuleNotFoundError:
            return False
        relative_path = name[len(from_module) :]
        for part in relative_path:
            if not hasattr(parent, part):
                return False
            parent = getattr(parent, part)
        return True


class FixMissing__future__AnnotationsImport(IParser):
    def handle_module(
        self, path: QualifiedName, module: types.ModuleType
    ) -> Module | None:
        result = super().handle_module(path, module)
        if result is None:
            return None
        result.imports.add(self._future(Identifier("annotations")))
        return result

    def _future(self, feature: Identifier) -> Import:
        return Import(
            name=feature, origin=QualifiedName((Identifier("__future__"), feature))
        )


class FixMissing__all__Attribute(IParser):
    def handle_module(
        self, path: QualifiedName, module: types.ModuleType
    ) -> Module | None:
        result = super().handle_module(path, module)
        if result is None:
            return None

        # don't override __all__
        for attr in result.attributes:
            if attr.name == Identifier("__all__"):
                return result

        all_names: list[str] = sorted(
            set(
                filter(
                    lambda name: not name.startswith("_"),
                    map(
                        str,
                        (
                            *(class_.name for class_ in result.classes),
                            *(attr.name for attr in result.attributes),
                            *(func.name for func in result.functions),
                            *(alias.name for alias in result.aliases),
                            *(
                                import_.name
                                for import_ in result.imports
                                if import_.name is not None
                            ),
                            *(sub_module.name for sub_module in result.sub_modules),
                        ),
                    ),
                )
            )
        )

        result.attributes.append(
            Attribute(
                name=Identifier("__all__"),
                value=self.handle_value(all_names),
                annotation=ResolvedType(name=QualifiedName.from_str("list[str]")),
            )
        )

        return result


class FixBuiltinTypes(IParser):
    _any_type = QualifiedName.from_str("typing.Any")

    _hidden_builtins = {
        getattr(types, name).__qualname__: name
        for name in dir(types)
        if isinstance(getattr(types, name), type)
        and getattr(getattr(types, name), "__module__", None)
        == "builtins"  # defined in types, but reports `builtins`
        and not hasattr(builtins, name)  # not actually available in `builtins`
    }
    """Types by their real name that are available in the `types` module,
    but report `builtins` at runtime."""

    _hidden_builtins_overrides = {
        "function": "typing.Callable",
        "builtin_function_or_method": "typing.Callable",
    }
    """Manual overrides for builtin types."""

    def handle_type(self, type_: type) -> QualifiedName:
        if type_.__qualname__ == "PyCapsule" and type_.__module__ == "builtins":
            return self._any_type

        result = super().handle_type(type_)

        if result[0] == "builtins":
            typename = result[1]

            if typename == "NoneType":
                return QualifiedName(
                    (Identifier("None"),)
                )  # just print None instead of types.NoneType

            # some types (e.g. `types.MappingProxyType`) report a wrong qualname
            #  at runtime, and module == `builtins`
            # we collect these upfront and translate their "builtin" name to the
            #  importable one
            hidden_builtin = self._hidden_builtins.get(typename)
            if hidden_builtin is not None:
                # some of these types are better described via the `typing`
                # special forms e.g. types.FunctionType -> typing.Callable,
                # so we use the override name
                hidden_builtin_override = self._hidden_builtins_overrides.get(typename)

                annotation = hidden_builtin_override or "types.%s" % hidden_builtin

                override_t = self.parse_annotation_str(annotation)
                if not isinstance(override_t, ResolvedType):
                    raise TypeError(
                        f"Expected ResolvedType for {annotation!r}, "
                        f"got {type(override_t).__name__}"
                    )
                return override_t.name

            return QualifiedName(result[1:])

        if result in {
            ("types", "GenericAlias"),
            ("typing", "Union"),
            ("typing", "_UnionGenericAlias"),
            ("types", "UnionType"),
        }:
            return QualifiedName(("typing", "TypeAlias"))

        return result

    def report_error(self, error: ParserError):
        if isinstance(error, NameResolutionError):
            if error.name[0] in ["PyCapsule"]:
                return
        super().report_error(error)


class FixRedundantBuiltinsAnnotation(IParser):
    def handle_attribute(self, path: QualifiedName, attr: Any) -> Attribute | None:
        result = super().handle_attribute(path, attr)
        if result is None:
            return None
        if attr is None or inspect.ismodule(attr):
            result.annotation = None
        return result


class FixMissingNoneHashFieldAnnotation(IParser):
    def handle_field(self, path: QualifiedName, field: Any) -> Field | None:
        result = super().handle_field(path, field)
        if result is None:
            return None
        if field is None and path[-1] == "__hash__":
            result.attribute.annotation = self.parse_annotation_str(
                "typing.ClassVar[None]"
            )
            result.attribute.value = None
            # Marking a class unhashable overrides object.__hash__.
            result.type_ignore = "assignment"
        return result


class FixPEP585CollectionNames(IParser):
    __typing_collection_names: set[Identifier] = set(
        Identifier(name)
        for name in (
            "Dict",
            "List",
            "Set",
            "Tuple",
            "FrozenSet",
            "Type",
        )
    )

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)
        if (
            not isinstance(result, ResolvedType)
            or len(result.name) != 2
            or result.name[0] != "typing"
        ):
            return result

        word = result.name[1]
        if word in self.__typing_collection_names:
            result.name = QualifiedName.from_str(f"{word.lower()}")

        return result


class FixTypingTypeNames(IParser):
    __typing_names: set[Identifier] = set(
        Identifier(name)
        for name in (
            "Annotated",
            "Any",
            "Buffer",
            "Callable",
            "Dict",
            "ItemsView",
            "Iterable",
            "Iterator",
            "KeysView",
            "List",
            "Literal",
            "Optional",
            "Sequence",
            "Set",
            "Tuple",
            "Union",
            "ValuesView",
            # Old pybind11 annotations were not capitalized
            "buffer",
            "iterable",
            "iterator",
            "sequence",
        )
    )
    __typing_extensions_names: set[Identifier] = set(
        Identifier(name)
        for name in (
            "buffer",
            "Buffer",
        )
    )

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)
        return self._parse_annotation_str(result)

    def _parse_annotation_str(
        self, result: ResolvedType | InvalidExpression | Value
    ) -> ResolvedType | InvalidExpression | Value:
        if not isinstance(result, ResolvedType):
            return result

        result.parameters = (
            [self._parse_annotation_str(p) for p in result.parameters]
            if result.parameters is not None
            else None
        )

        if len(result.name) != 1:
            return result

        word = result.name[0]
        if word in self.__typing_names:
            package = "typing"
            if word in self.__typing_extensions_names:
                package = "typing_extensions"
            result.name = QualifiedName.from_str(
                f"{package}.{word[0].upper()}{word[1:]}"
            )
        if word == "function" and result.parameters is None:
            result.name = QualifiedName.from_str("typing.Callable")
        if word in ("object", "handle") and result.parameters is None:
            result.name = QualifiedName.from_str("typing.Any")

        return result


class FixCurrentModulePrefixInTypeNames(IParser):
    def __init__(self):
        super().__init__()
        self.__current_module: QualifiedName = QualifiedName()

    def handle_alias(self, path: QualifiedName, origin: Any) -> Alias | None:
        result = super().handle_alias(path, origin)
        if result is None:
            return None
        result.origin = self._strip_current_module(result.origin)
        return result

    def handle_attribute(self, path: QualifiedName, attr: Any) -> Attribute | None:
        result = super().handle_attribute(path, attr)
        if result is None:
            return None
        if result.annotation is not None:
            result.annotation = self._strip_current_module_prefix(result.annotation)
        return result

    def handle_module(
        self, path: QualifiedName, module: types.ModuleType
    ) -> Module | None:
        tmp = self.__current_module
        self.__current_module = path
        result = super().handle_module(path, module)
        self.__current_module = tmp
        return result

    def handle_type(self, type_: type) -> QualifiedName:
        result = super().handle_type(type_)
        return self._strip_current_module(result)

    def handle_value(self, value: Any) -> Value:
        result = super().handle_value(value)
        if inspect.isroutine(value):
            result.repr = str(
                self._strip_current_module(QualifiedName.from_str(result.repr))
            )
        return result

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)
        return self._strip_current_module_prefix(result)

    def _strip_current_module_prefix(
        self, annotation: ResolvedType | InvalidExpression | Value
    ) -> ResolvedType | InvalidExpression | Value:
        """
        Strip the current module prefix from all resolved type names in an
        annotation tree.

        Python may evaluate local annotations such as ``list[Token]`` into
        runtime generics like ``list[mymodule.MyClass.Token]``. The outer
        container type (``list`` / ``typing.Optional`` / ``dict``) is valid,
        but nested parameters that point back into the current module should be
        rendered as local names in the generated stub.
        """
        if not isinstance(annotation, ResolvedType):
            return annotation

        annotation.name = self._strip_current_module(annotation.name)
        if annotation.parameters is not None:
            annotation.parameters = [
                self._strip_current_module_prefix(parameter)
                for parameter in annotation.parameters
            ]
        return annotation

    def _strip_current_module(self, name: QualifiedName) -> QualifiedName:
        if name[: len(self.__current_module)] == self.__current_module:
            return QualifiedName(name[len(self.__current_module) :])
        return name


class FixValueReprRandomAddress(IParser):
    """
    repr examples:
        <capsule object NULL at 0x7fdfdf8b5f20> # PyCapsule
        <foo.bar.Baz object at 0x7fdfdf8b5f20>
        <WeakKeyDictionary at 0x7f89ddd7ecf0>  # no "object" keyword
    """

    _pattern = re.compile(
        r"<(?P<name>[\w.]+(?:\s+object)?)"
        r"(?:\s+\w+)*"
        r"\s+at\s+"
        r"0x[a-fA-F0-9]+>"
    )

    def handle_value(self, value: Any) -> Value:
        result = super().handle_value(value)
        result.repr = self._pattern.sub(r"<\g<name>>", result.repr)
        return result


_NDARRAY = QualifiedName.from_str("numpy.ndarray")
_ARRAY_LIKE = QualifiedName.from_str("numpy.typing.ArrayLike")
_NDARRAY_ALIAS = QualifiedName.from_str("numpy.typing.NDArray")
_ARRAY_FLAGS = {
    QualifiedName.from_str(f"flags.{flag}"): QualifiedName.from_str(
        f"numpy.ndarray.flags.{flag}"
    )
    for flag in ("writeable", "c_contiguous", "f_contiguous")
}
_QUOTED_ARRAY_FLAGS = {f'"{flag}"': name for flag, name in _ARRAY_FLAGS.items()}
_NUMPY_SCALARS = {
    QualifiedName.from_str("bool"),
    *(
        QualifiedName.from_str(f"numpy.{name}")
        for name in (
            "bool_",
            "uint8",
            "int8",
            "uint16",
            "int16",
            "uint32",
            "int32",
            "uint64",
            "int64",
            "float16",
            "float32",
            "float64",
            "complex32",
            "complex64",
            "longcomplex",
        )
    ),
}


@dataclass
class _NumpyArray:
    """Array semantics shared by the formatters, independent of docstring syntax."""

    array_type: QualifiedName
    dtype: QualifiedName
    dimensions: list[int | str]
    flags: list[QualifiedName]

    @classmethod
    def from_pybind11_3(
        cls, base: Annotation, metadata: list[Annotation]
    ) -> _NumpyArray | None:
        # Annotated[ArrayLike, T, ...] or NDArray[T] with optional Annotated metadata.
        if not isinstance(base, ResolvedType):
            return None
        if base.name == _ARRAY_LIKE and not base.parameters and metadata:
            array_type = _ARRAY_LIKE
            scalar, *metadata = metadata
        elif (
            base.name == _NDARRAY_ALIAS
            and base.parameters
            and len(base.parameters) == 1
        ):
            array_type = _NDARRAY
            (scalar,) = base.parameters
        else:
            return None
        if not isinstance(scalar, ResolvedType) or scalar.name not in _NUMPY_SCALARS:
            return None
        if not metadata:
            return cls(array_type, scalar.name, [], [])

        # Eigen adds a quoted shape such as "[m, 4]" followed by quoted flags.
        shape, *items = metadata
        if (
            not isinstance(shape, Value)
            or not shape.repr.startswith('"[')
            or not shape.repr.endswith(']"')
        ):
            return None
        dimensions: list[int | str] = []
        for part in shape.repr[2:-2].split(","):
            dim = part.strip()
            if dim in ("m", "n"):
                dimensions.append(dim)
            elif dim.isdecimal():
                dimensions.append(int(dim))
            else:
                return None
        flags = []
        for item in items:
            if not isinstance(item, Value) or item.repr not in _QUOTED_ARRAY_FLAGS:
                return None
            flags.append(_QUOTED_ARRAY_FLAGS[item.repr])
        return cls(array_type, scalar.name, dimensions, flags)

    @classmethod
    def from_pybind11_2(cls, array: ResolvedType) -> _NumpyArray | None:
        # ARRAY_T[SCALAR[m, 4], *flags]
        if not array.parameters:
            return None
        scalar, *items = array.parameters
        if not isinstance(scalar, ResolvedType) or scalar.name not in _NUMPY_SCALARS:
            return None
        dimensions: list[int | str] = []
        for dim in scalar.parameters or []:
            if isinstance(dim, Value) and dim.repr.isdecimal():
                dimensions.append(int(dim.repr))
            elif isinstance(dim, ResolvedType):
                dimensions.append(str(dim.name))
            else:
                return None
        flags = []
        for item in items:
            if not isinstance(item, ResolvedType):
                return None
            flags.append(item.name)
        return cls(array.name, scalar.name, dimensions, flags)


class FixNumpyArrayDimAnnotation(IParser):
    __array_names = {
        _NDARRAY,
        *(
            QualifiedName.from_str(f"scipy.sparse.{storage}_{arr}")
            for storage in ["bsr", "coo", "csr", "csc", "dia", "dok", "lil"]
            for arr in ["array", "matrix"]
        ),
    }
    __DIM_VARS = ["n", "m"]

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        # pybind11 3 already emits valid NumPy annotations.
        result = super().parse_annotation_str(annotation_str)
        if (
            not isinstance(result, ResolvedType)
            or result.name not in self.__array_names
        ):
            return result
        array = _NumpyArray.from_pybind11_2(result)
        if array is None:
            return result

        params = [
            self.parse_annotation_str(str(array.array_type)),
            ResolvedType(array.dtype),
        ]
        if array.dimensions:
            params.append(
                self.handle_value(self.__wrap_with_size_helper(array.dimensions))
            )
        params.extend(ResolvedType(flag) for flag in array.flags)
        return ResolvedType(QualifiedName.from_str("typing.Annotated"), params)

    def __wrap_with_size_helper(self, dims: list[int | str]) -> FixedSize | DynamicSize:
        if all(isinstance(d, int) for d in dims):
            return_t = FixedSize
        else:
            return_t = DynamicSize

        # TRICK: Use `self.handle_type` to make `FixedSize`/`DynamicSize`
        #        properly added to the list of imports
        self.handle_type(return_t)
        return return_t(*dims)  # type: ignore[arg-type]

    def report_error(self, error: ParserError) -> None:
        if (
            isinstance(error, NameResolutionError)
            and len(error.name) == 1
            and len(error.name[0]) == 1
            and error.name[0] in self.__DIM_VARS
        ):
            # Ignores all unknown 'm' and 'n' regardless of the context
            return
        super().report_error(error)


class _FixNumpyArray(IParser):
    """Read the array before applying the selected output format."""

    def parse_generic_type(
        self, name: QualifiedName, parameters: list[str]
    ) -> ResolvedType:
        # Read NDArray[T] together with its metadata, before the inner type
        # is formatted on its own or adds an unused numpy.typing import.
        if (
            name == ("typing", "Annotated")
            and len(parameters) >= 2
            and parameters[0].lstrip().startswith("numpy.typing.")
        ):
            array = _NumpyArray.from_pybind11_3(
                self.parse_type_str(parameters[0]),
                [self.parse_annotation_str(p) for p in parameters[1:]],
            )
            if array is not None:
                return self._format_array(array)
        return super().parse_generic_type(name, parameters)

    def parse_annotation_str(self, annotation_str: str) -> Annotation:
        result = super().parse_annotation_str(annotation_str)
        if not isinstance(result, ResolvedType):
            return result
        if result.name == _NDARRAY_ALIAS:
            array = _NumpyArray.from_pybind11_3(result, [])
        elif result.name == _NDARRAY:
            array = _NumpyArray.from_pybind11_2(result)
        else:
            return result
        return self._format_array(array) if array is not None else result

    def _format_array(self, array: _NumpyArray) -> ResolvedType:
        raise NotImplementedError


class FixNumpyArrayDimTypeVar(_FixNumpyArray):
    __DIM_VARS: set[str] = set()
    __local_types: set[str] = set()

    def handle_module(
        self, path: QualifiedName, module: types.ModuleType
    ) -> Module | None:
        result = super().handle_module(path, module)
        if result is None:
            return None

        if self.__DIM_VARS:
            # the TypeVar_'s generated code will reference `typing`
            result.imports.add(
                Import(name=None, origin=QualifiedName.from_str("typing"))
            )

            for name in self.__DIM_VARS:
                result.type_vars.append(
                    TypeVar_(
                        name=Identifier(name),
                        bound=self.parse_annotation_str("int"),
                    ),
                )

        self.__DIM_VARS.clear()

        return result

    def call_with_local_types(self, parameters: list[str], func: Callable[[], T]) -> T:
        original_local_types = self.__local_types.copy()
        self.__local_types.update(parameters)
        result = super().call_with_local_types(parameters, func)
        self.__local_types = original_local_types
        return result

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)

        if not isinstance(result, ResolvedType):
            return result

        if len(result.name) == 1 and result.name[0] in self.__local_types:
            return result

        # handle unqualified, single-letter annotation as a TypeVar
        if len(result.name) == 1 and len(result.name[0]) == 1:
            result.name = QualifiedName.from_str(result.name[0].upper())
            self.__DIM_VARS.add(result.name[0])

        if result.name == _NDARRAY and not result.parameters:
            result.parameters = [
                self.parse_annotation_str("Any"),
                self.parse_annotation_str("numpy.dtype"),
            ]
        return result

    def _format_array(self, array: _NumpyArray) -> ResolvedType:
        # numpy.dtype needs a NumPy scalar, not the builtin bool.
        scalar = (
            QualifiedName.from_str("numpy.bool_")
            if array.dtype == ("bool",)
            else array.dtype
        )
        dtype = ResolvedType(
            QualifiedName.from_str("numpy.dtype"), [ResolvedType(scalar)]
        )
        if array.dimensions:
            shape = ResolvedType(
                QualifiedName.from_str("tuple"),
                [
                    self.parse_annotation_str(
                        f"Literal[{dim}]" if isinstance(dim, int) else dim
                    )
                    for dim in array.dimensions
                ],
            )
        else:
            shape = self.parse_annotation_str("Any")
        return ResolvedType(_NDARRAY, [shape, dtype])

    def report_error(self, error: ParserError) -> None:
        if (
            isinstance(error, NameResolutionError)
            and len(error.name) == 1
            and error.name[0] in self.__DIM_VARS
        ):
            # allow type variables, which are manually resolved in `handle_module`
            return
        super().report_error(error)


class FixNumpyArrayRemoveParameters(_FixNumpyArray):
    def _format_array(self, array: _NumpyArray) -> ResolvedType:
        return ResolvedType(array.array_type)

    def parse_annotation_str(self, annotation_str: str) -> Annotation:
        result = super().parse_annotation_str(annotation_str)
        # Strip even non-pybind11 generic arrays, e.g. ndarray[Any, dtype[T]].
        if isinstance(result, ResolvedType) and result.name in (
            _NDARRAY,
            _NDARRAY_ALIAS,
        ):
            return ResolvedType(_NDARRAY)
        return result


class FixScipyTypeArguments(IParser):
    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)

        if not isinstance(result, ResolvedType):
            return result

        # scipy.sparse arrays/matrices are not currently generic and do not accept type
        # arguments
        if result.name[:2] == ("scipy", "sparse"):
            result.parameters = None

        return result


class FixNumpyDtype(IParser):
    __numpy_dtype = QualifiedName.from_str("numpy.dtype")

    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)

        if not isinstance(result, ResolvedType):
            return result

        # pybind11 3 spells this numpy.bool, which is missing in NumPy 1.24–1.26.
        # Resolve the portable name before FixMissingImports looks it up.
        if result.name == ("numpy", "bool"):
            result.name = QualifiedName.from_str("numpy.bool_")

        if result.parameters:
            return result

        # numpy.dtype is generic and should have a type argument
        if result.name[:1] == ("dtype",) or result.name[:2] == ("numpy", "dtype"):
            result.name = self.__numpy_dtype
            result.parameters = [self.parse_annotation_str("Any")]

        return result


class FixNumpyArrayFlags(IParser):
    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        result = super().parse_annotation_str(annotation_str)
        if isinstance(result, ResolvedType) and result.name == _NDARRAY:
            for param in result.parameters or []:
                if isinstance(param, ResolvedType) and param.name in _ARRAY_FLAGS:
                    param.name = _ARRAY_FLAGS[param.name]

        return result

    def report_error(self, error: ParserError) -> None:
        if isinstance(error, NameResolutionError) and error.name in _ARRAY_FLAGS:
            return
        super().report_error(error)


class FixRedundantMethodsFromBuiltinObject(IParser):
    def handle_method(self, path: QualifiedName, method: Any) -> list[Method]:
        result = super().handle_method(path, method)
        return [
            m
            for m in result
            if not (
                m.function.name == "__init__"
                and m.function.doc == object.__init__.__doc__
            )
        ]


class ReplaceReadWritePropertyWithField(IParser):
    def handle_class_member(
        self, path: QualifiedName, class_: type, obj: Any
    ) -> Docstring | Alias | Class | list[Method] | Field | Property | None:
        result = super().handle_class_member(path, class_, obj)
        if isinstance(result, Property):
            if (
                result.doc is None
                and result.getter is not None
                and result.setter is not None
                and len(result.getter.args) == 1
                and len(result.setter.args) == 2
                and result.getter.doc is None
                and result.setter.doc is None
                and result.getter.returns == result.setter.args[1].annotation
            ):
                return Field(
                    attribute=Attribute(
                        name=result.name, annotation=result.getter.returns, value=None
                    ),
                    modifier=None,
                )
        return result


class FixMissingFieldDocString(IParser):
    """Extracts docstrings for `def_property_readonly_static` and `def_property_static`."""

    def handle_class_member(
        self, path: QualifiedName, class_: type, obj: Any
    ) -> Docstring | Alias | Class | list[Method] | Field | Property | None:
        result = super().handle_class_member(path, class_, obj)

        # `ParserDispatchMixin.handle_class_member` classifies static properties as `Field` instead of `Property`.
        if isinstance(result, Field):
            obj2 = class_.__dict__[path[-1]]
            doc = getattr(obj2, "__doc__", None)

            # If the current item is a static property, `obj` contains the fully resolved value,
            # but `obj2` contains a `pybind11_builtins.pybind11_static_property` proxy object.
            # In Python 3.12+, this proxy object has a `__doc__` attribute.
            if obj is not obj2 and isinstance(doc, str):
                result.attribute.doc = Docstring(doc)
        return result


class FixMissingFixedSizeImport(IParser):
    def parse_annotation_str(
        self, annotation_str: str
    ) -> ResolvedType | InvalidExpression | Value:
        # Accommodate to
        # https://github.com/pybind/pybind11/pull/4679
        result = super().parse_annotation_str(annotation_str)
        if (
            isinstance(result, Value)
            and result.repr.startswith("FixedSize(")
            and result.repr.endswith(")")
        ):
            try:
                dimensions = map(
                    int,
                    result.repr[len("FixedSize(") : -len(")")].split(","),
                )
            except ValueError:
                pass
            else:
                # call `handle_type` to trigger implicit import
                self.handle_type(FixedSize)
                return self.handle_value(FixedSize(*dimensions))
        return result


class FixMissingEnumMembersAnnotation(IParser):
    __class_var_dict = ResolvedType(
        name=QualifiedName.from_str("typing.ClassVar"),
        parameters=[ResolvedType(name=QualifiedName.from_str("dict"))],
    )

    def handle_field(self, path: QualifiedName, field: Any) -> Field | None:
        result = super().handle_field(path, field)
        if result is None:
            return None
        if (
            path[-1] == "__members__"
            and isinstance(field, dict)
            and result.attribute.annotation == self.__class_var_dict
        ):
            assert isinstance(result.attribute.annotation, ResolvedType)
            dict_type = self._guess_dict_type(field)
            if dict_type is not None:
                result.attribute.annotation.parameters = [dict_type]
        return result

    def _guess_dict_type(self, d: dict) -> ResolvedType | None:
        if len(d) == 0:
            return None
        key_types = set()
        value_types = set()
        for key, value in d.items():
            key_types.add(self.handle_type(type(key)))
            value_types.add(self.handle_type(type(value)))
        if len(key_types) == 1:
            key_type = [ResolvedType(name=t) for t in key_types][0]
        else:
            union_t = self.parse_annotation_str("typing.Union")
            assert isinstance(union_t, ResolvedType)
            key_type = ResolvedType(
                name=union_t.name, parameters=[ResolvedType(name=t) for t in key_types]
            )
        if len(value_types) == 1:
            value_type = [ResolvedType(name=t) for t in value_types][0]
        else:
            union_t = self.parse_annotation_str("typing.Union")
            assert isinstance(union_t, ResolvedType)
            value_type = ResolvedType(
                name=union_t.name,
                parameters=[ResolvedType(name=t) for t in value_types],
            )
        dict_t = self.parse_annotation_str("typing.Dict")
        assert isinstance(dict_t, ResolvedType)
        return ResolvedType(
            name=dict_t.name,
            parameters=[key_type, value_type],
        )


class FixPybind11EnumStrDoc(IParser):
    def handle_class_member(
        self, path: QualifiedName, class_: type, obj: Any
    ) -> Docstring | Alias | Class | list[Method] | Field | Property | None:
        result = super().handle_class_member(path, class_, obj)
        if not isinstance(result, list) or not hasattr(  # list[Method]
            class_, "__members__"
        ):  # class is enum
            return result
        for method in result:
            assert isinstance(method, Method)
            if (
                method.function.name != "__str__"
                or method.function.doc != "name(self: handle) -> str\n"
            ):
                continue
            method.function.args = [
                Argument(
                    name=Identifier("self"),
                    # annotation=ResolvedType(self.handle_type(class_)),
                )
            ]
            method.function.returns = ResolvedType(name=QualifiedName.from_str("str"))
            # Note: Wrong function name in __str.__.__doc__ triggered
            #       generic (*args, **kwargs) signature which in turn
            #       recognized as a static method signature
            method.modifier = None
            method.function.doc = None
        return result


class OverridePrintSafeValues(IParser):
    _print_safe_values: re.Pattern | None

    def __init__(self):
        super().__init__()
        self._print_safe_values = None

    def set_print_safe_value_pattern(self, pattern: re.Pattern):
        self._print_safe_values = pattern

    def parse_value_str(self, value: str) -> Value | InvalidExpression:
        result = super().parse_value_str(value)
        if (
            self._print_safe_values is not None
            and isinstance(result, Value)
            and not result.is_print_safe
            and self._print_safe_values.match(result.repr) is not None
        ):
            result.is_print_safe = True
        return result


class RewritePybind11EnumValueRepr(IParser):
    _pybind11_enum_pattern = re.compile(r"<(?P<enum>\w+(\.\w+)+): (?P<value>-?\d+)>")
    # _pybind11_enum_pattern = re.compile(r"<(?P<enum>\w+(\.\w+)+): (?P<value>\d+)>")
    _unknown_enum_classes: set[str] = set()

    def __init__(self):
        super().__init__()
        self._pybind11_enum_locations: dict[re.Pattern, str] = {}

    def set_pybind11_enum_locations(self, locations: dict[re.Pattern, str]):
        self._pybind11_enum_locations = locations

    def parse_value_str(self, value: str) -> Value | InvalidExpression:
        value = value.strip()
        match = self._pybind11_enum_pattern.match(value)
        if match is not None:
            enum_qual_name = match.group("enum")
            enum_class_str, entry = enum_qual_name.rsplit(".", maxsplit=1)
            for pattern, prefix in self._pybind11_enum_locations.items():
                if pattern.match(enum_class_str) is None:
                    continue
                enum_class = self.parse_annotation_str(f"{prefix}.{enum_class_str}")
                if isinstance(enum_class, ResolvedType):
                    return Value(repr=f"{enum_class.name}.{entry}", is_print_safe=True)
        return super().parse_value_str(value)

    def report_error(self, error: ParserError) -> None:
        if isinstance(error, InvalidExpressionError):
            match = self._pybind11_enum_pattern.match(error.expression)
            if match is not None:
                enum_qual_name = match.group("enum")
                enum_class_str, entry = enum_qual_name.rsplit(".", maxsplit=1)
                self._unknown_enum_classes.add(enum_class_str)
        super().report_error(error)

    def finalize(self):
        if self._unknown_enum_classes:
            logger.warning(
                "Enum-like str representations were found with no "
                "matching mapping to the enum class location.\n"
                "Use `--enum-class-locations` to specify "
                "full path to the following enum(s):\n"
                + "\n".join(f" - {c}" for c in self._unknown_enum_classes)
            )
        super().finalize()
