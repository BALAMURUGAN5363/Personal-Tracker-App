"""Shared pieces for the Pydantic schemas."""

from __future__ import annotations

from typing import Annotated, Any

import pydantic
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.constants import MAX_ENTRY_MINOR
from app.core.exceptions import ValidationError

# Strict, so a float such as 299.0 is refused instead of quietly converted.
EntryAmount = Annotated[int, Field(strict=True, ge=0, le=MAX_ENTRY_MINOR)]
BalanceAmount = Annotated[int, Field(strict=True, ge=-MAX_ENTRY_MINOR, le=MAX_ENTRY_MINOR)]
RequiredText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


def blank_to_none(value: Any) -> Any:
    return None if isinstance(value, str) and not value.strip() else value


class Schema(BaseModel):
    """An immutable value passed between layers. Unknown fields are refused."""

    model_config = ConfigDict(frozen=True, extra="forbid", from_attributes=True)


def validated[S: Schema](schema: type[S], **values: Any) -> S:
    """Build ``schema``, reporting the first problem as an application ``ValidationError``."""
    try:
        return schema(**values)
    except pydantic.ValidationError as exc:
        error = exc.errors()[0]
        field = str(error["loc"][0]) if error["loc"] else None
        if error["type"] == "value_error":
            message = str(error["ctx"]["error"])
        else:
            label = (field or "value").removesuffix("_id").removesuffix("_minor")
            message = f"{label.replace('_', ' ').capitalize()}: {error['msg']}"
        raise ValidationError(message, field=field) from exc
