"""What the tests of forms have in common."""

from __future__ import annotations

from dataclasses import replace
from typing import Never, cast

from cobito._form_schema_logic import FieldKind, FormField


def field_of(kind: FieldKind, **given: object) -> FormField:
    base = FormField(name="f", title="Field", kind=kind, required=False)
    return replace(base, **given)


def field_of_no_kind(kind: object, **given: object) -> FormField:
    """A field of none of the kinds there are."""
    return field_of(cast("Never", kind), **given)
