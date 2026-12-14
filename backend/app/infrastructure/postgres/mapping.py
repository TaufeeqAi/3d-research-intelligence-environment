"""Conversion between table rows and domain dataclasses.

A domain model's field names are the column names of its table, so the mapping is derived from
the dataclass instead of being written out per model. Only representation differs: vocabularies
are stored as text, tuples as JSON arrays, value objects as JSON objects.
"""

from collections.abc import Callable, Mapping
from dataclasses import fields
from enum import StrEnum
from types import NoneType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

from sqlalchemy import Row, Table

# Maintained by database triggers; never written by the application.
_DATABASE_MANAGED = frozenset({"row_version", "updated_at"})

type Converter = Callable[[Any], Any]


def _identity(value: Any) -> Any:
    return value


def _converter(annotation: Any) -> Converter:
    origin = get_origin(annotation)
    if origin in (Union, UnionType):
        inner = [argument for argument in get_args(annotation) if argument is not NoneType]
        if len(inner) == 1:
            convert = _converter(inner[0])
            return lambda value: None if value is None else convert(value)
        return _identity
    if isinstance(annotation, type) and issubclass(annotation, StrEnum):
        return annotation
    if origin is tuple:
        element = get_args(annotation)[0]
        if hasattr(element, "from_json"):
            return lambda value: tuple(element.from_json(item) for item in value)
        return tuple
    return _identity


_PLANS: dict[type[Any], tuple[tuple[str, Converter], ...]] = {}


def _plan(model: type[Any]) -> tuple[tuple[str, Converter], ...]:
    plan = _PLANS.get(model)
    if plan is None:
        hints = get_type_hints(model)
        plan = tuple((item.name, _converter(hints[item.name])) for item in fields(model))
        _PLANS[model] = plan
    return plan


def to_model[T](model: type[T], row: Row[Any]) -> T:
    """The model of a row. A field without a column in the row keeps its default, so one
    model can serve tables that share most columns (retrieval and research runs)."""
    data = row._mapping
    return model(**{name: convert(data[name]) for name, convert in _plan(model) if name in data})


def _stored(value: Any) -> Any:
    if isinstance(value, StrEnum):
        return value.value
    if isinstance(value, tuple):
        return [item.as_json() if hasattr(item, "as_json") else item for item in value]
    if isinstance(value, Mapping):
        return dict(value)
    return value


def to_values(instance: Any, table: Table) -> dict[str, Any]:
    """Column values for inserting a domain object into ``table``."""
    return {
        item.name: _stored(getattr(instance, item.name))
        for item in fields(instance)
        if item.name in table.c and item.name not in _DATABASE_MANAGED
    }
