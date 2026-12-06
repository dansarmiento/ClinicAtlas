"""Shared strict Pydantic v2 primitives, canonical serialization, and ceiling helpers."""

from __future__ import annotations

import hashlib
import json
import math
import re
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, Strict

from clinic_atlas.contracts.constants import ISOCHRONE_COORD_DECIMALS, POINT_COORD_DECIMALS


class StrictContractModel(BaseModel):
    """Base immutable Pydantic v2 model forbidding undeclared fields and NaN/Inf floats."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
    )


def _reject_blank_str(value: str) -> str:
    if not value.strip():
        raise ValueError("String value must not be empty or whitespace-only.")
    return value


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _coerce_strict_iso_date(value: object) -> date:
    """Accept ONLY datetime.date (not datetime) or exact YYYY-MM-DD ISO strings."""
    if isinstance(value, datetime):
        raise ValueError("Expected ISO YYYY-MM-DD date, got datetime.")
    if isinstance(value, date):
        return value
    if isinstance(value, str) and _ISO_DATE_RE.fullmatch(value):
        return date.fromisoformat(value)
    raise ValueError(
        f"Expected date or exact YYYY-MM-DD ISO string, got {type(value).__name__}: {value!r}."
    )


def _coerce_finite_float(value: object) -> float:
    # Intentionally accept int (strictly excluding bool) alongside float so JSON numeric literals
    # without decimal points (e.g., 0 or -118) deserialize cleanly without losing type strictness.
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"Expected finite int or float, got {type(value).__name__}.")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Non-finite float (NaN or Inf) is forbidden.")
    return result


def _validate_decimal_places(value: float, max_decimals: int, kind: str) -> float:
    dec = Decimal(str(value))
    exp = dec.as_tuple().exponent
    if not isinstance(exp, int):
        raise ValueError(f"{kind} must be a finite decimal number.")
    if exp < -max_decimals:
        raise ValueError(
            f"{kind} {value} has {-exp} decimal places, exceeding limit of {max_decimals}."
        )
    return value


def _validate_lat(value: float, max_decimals: int) -> float:
    if not (-90.0 <= value <= 90.0):
        raise ValueError(f"Latitude {value} out of WGS84 bounds [-90, 90].")
    return _validate_decimal_places(value, max_decimals, "Latitude")


def _validate_lon(value: float, max_decimals: int) -> float:
    if not (-180.0 <= value <= 180.0):
        raise ValueError(f"Longitude {value} out of WGS84 bounds [-180, 180].")
    return _validate_decimal_places(value, max_decimals, "Longitude")


def _validate_lat6(value: float) -> float:
    return _validate_lat(value, POINT_COORD_DECIMALS)


def _validate_lon6(value: float) -> float:
    return _validate_lon(value, POINT_COORD_DECIMALS)


def _validate_lat4(value: float) -> float:
    return _validate_lat(value, ISOCHRONE_COORD_DECIMALS)


def _validate_lon4(value: float) -> float:
    return _validate_lon(value, ISOCHRONE_COORD_DECIMALS)


def _validate_positive_float(value: float) -> float:
    if value <= 0.0:
        raise ValueError(f"Expected strictly positive finite float, got {value}.")
    return value


def _validate_non_negative_float(value: float) -> float:
    if value < 0.0:
        raise ValueError(f"Expected non-negative finite float, got {value}.")
    return value


def _validate_percentage_float(value: float) -> float:
    if not (0.0 <= value <= 100.0):
        raise ValueError(f"Percentage {value} must satisfy 0.0 <= value <= 100.0.")
    return value


StrictBool = Annotated[bool, Strict()]
StrictInt = Annotated[int, Strict()]
StrictStr = Annotated[str, Strict()]
StrictIsoDate = Annotated[date, BeforeValidator(_coerce_strict_iso_date)]
NonEmptyStr = Annotated[str, Strict(), Field(min_length=1), AfterValidator(_reject_blank_str)]
NonNegativeInt = Annotated[int, Strict(), Field(ge=0)]
PositiveInt = Annotated[int, Strict(), Field(gt=0)]

FiniteFloat = Annotated[float, BeforeValidator(_coerce_finite_float)]
PositiveFiniteFloat = Annotated[FiniteFloat, AfterValidator(_validate_positive_float)]
NonNegativeFiniteFloat = Annotated[FiniteFloat, AfterValidator(_validate_non_negative_float)]
PercentageFloat = Annotated[FiniteFloat, AfterValidator(_validate_percentage_float)]

Lat6 = Annotated[FiniteFloat, AfterValidator(_validate_lat6)]
Lon6 = Annotated[FiniteFloat, AfterValidator(_validate_lon6)]
Lat4 = Annotated[FiniteFloat, AfterValidator(_validate_lat4)]
Lon4 = Annotated[FiniteFloat, AfterValidator(_validate_lon4)]

Sha256Hex = Annotated[str, Strict(), Field(pattern=r"^[0-9a-f]{64}$")]
OciDigest = Annotated[str, Strict(), Field(pattern=r"^sha256:[0-9a-f]{64}$")]
ZipCode5 = Annotated[str, Strict(), Field(pattern=r"^\d{5}$")]
YearMonth = Annotated[str, Strict(), Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")]


def canonical_json_bytes(model: BaseModel) -> bytes:
    """Serialize any Pydantic v2 model into compact, canonically key-sorted UTF-8 JSON bytes."""
    payload = model.model_dump(mode="json")
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def canonical_sha256(model: BaseModel) -> str:
    """Compute lowercase SHA-256 hex digest of a model's canonical compact JSON representation."""
    return hashlib.sha256(canonical_json_bytes(model)).hexdigest()


def assert_byte_ceiling(data: BaseModel | bytes, max_bytes: int, label: str) -> int:
    """Verify serialized artifact size is strictly below its SI decimal byte ceiling."""
    raw = data if isinstance(data, bytes) else canonical_json_bytes(data)
    size = len(raw)
    if size >= max_bytes:
        raise ValueError(f"{label} size {size} bytes meets or exceeds ceiling {max_bytes} bytes.")
    return size
