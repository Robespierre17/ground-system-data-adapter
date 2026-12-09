"""Small parsers shared by adapters. Each failure is recorded on the builder."""

from __future__ import annotations

import math
from datetime import datetime

from gsda.assemble import Builder
from gsda.codes import Code
from gsda.models import FailureCategory, OrbitRegime, Polarization, RfBand
from gsda.timeutil import TimeError, has_explicit_offset, parse_timestamp, timezone_offset_matches
from gsda.units import UnitError, normalize_azimuth_deg, to_bps, to_bytes, to_degrees, to_hz
from gsda.vocab import (
    classify_failure,
    cospar_is_plausible,
    parse_band,
    parse_orbit_regime,
    parse_polarization,
)


def blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def require_timestamp(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
    assume_tz: str | None = None,
    zone_hint: str | None = None,
) -> datetime | None:
    if blank(value):
        builder.error(Code.MISSING_FIELD, f"{path} is required", path=path, record_id=record_id)
        return None
    return _timestamp(
        builder,
        value,
        path=path,
        record_id=record_id,
        assume_tz=assume_tz,
        zone_hint=zone_hint,
    )


def optional_timestamp(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
    assume_tz: str | None = None,
    zone_hint: str | None = None,
) -> datetime | None:
    if blank(value):
        return None
    return _timestamp(
        builder,
        value,
        path=path,
        record_id=record_id,
        assume_tz=assume_tz,
        zone_hint=zone_hint,
    )


def _timestamp(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
    assume_tz: str | None,
    zone_hint: str | None,
) -> datetime | None:
    explicit = has_explicit_offset(value)
    try:
        parsed = parse_timestamp(value, assume_tz=None if explicit else assume_tz)
    except TimeError as exc:
        builder.error(exc.code, f"{path}: {exc}", path=path, record_id=record_id)
        return None
    if explicit and zone_hint and not blank(zone_hint):
        hint = str(zone_hint).strip()
        try:
            agrees = timezone_offset_matches(parsed, hint)
        except TimeError as exc:
            builder.warning(
                exc.code,
                f"{path}: ignored time zone {hint!r} ({exc})",
                path=path,
                record_id=record_id,
            )
        else:
            if not agrees:
                builder.warning(
                    Code.TIMEZONE_IGNORED,
                    (
                        f"{path}: timestamp already has an offset, "
                        f"so time zone {hint!r} was not applied"
                    ),
                    path=path,
                    record_id=record_id,
                )
    return parsed


def optional_float(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
) -> float | None:
    if blank(value):
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        builder.error(
            Code.INVALID_NUMBER,
            f"{path} must be a number",
            path=path,
            record_id=record_id,
        )
        return None
    try:
        number = float(str(value).strip()) if isinstance(value, str) else float(value)
    except ValueError:
        builder.error(
            Code.INVALID_NUMBER,
            f"{path} must be a number, got {value!r}",
            path=path,
            record_id=record_id,
        )
        return None
    if not math.isfinite(number):
        builder.error(
            Code.INVALID_NUMBER,
            f"{path} must be finite",
            path=path,
            record_id=record_id,
        )
        return None
    return number


def optional_int(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
    minimum: int | None = None,
    maximum: int | None = None,
) -> int | None:
    if blank(value):
        return None
    if isinstance(value, bool):
        builder.error(
            Code.INVALID_NUMBER, f"{path} must be an integer", path=path, record_id=record_id
        )
        return None
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    elif isinstance(value, str):
        try:
            number = int(value.strip(), 10)
        except ValueError:
            builder.error(
                Code.INVALID_NUMBER,
                f"{path} must be an integer, got {value!r}",
                path=path,
                record_id=record_id,
            )
            return None
    else:
        builder.error(
            Code.INVALID_TYPE, f"{path} must be an integer", path=path, record_id=record_id
        )
        return None
    if (minimum is not None and number < minimum) or (maximum is not None and number > maximum):
        builder.error(
            Code.OUT_OF_RANGE,
            f"{path} must be between {minimum} and {maximum}",
            path=path,
            record_id=record_id,
        )
        return None
    return number


def elevation_deg(
    builder: Builder,
    value: object,
    unit: object,
    *,
    path: str,
    record_id: str | None,
) -> float | None:
    if blank(value):
        return None
    if blank(unit):
        builder.error(
            Code.MISSING_FIELD, f"{path} is missing a unit", path=path, record_id=record_id
        )
        return None
    number = optional_float(builder, value, path=path, record_id=record_id)
    if number is None or not isinstance(unit, str):
        if not isinstance(unit, str):
            builder.error(
                Code.INVALID_UNIT, f"{path} unit must be a string", path=path, record_id=record_id
            )
        return None
    try:
        degrees = to_degrees(number, unit)
    except UnitError as exc:
        builder.error(exc.code, f"{path}: {exc}", path=path, record_id=record_id)
        return None
    if not -90.0 <= degrees <= 90.0:
        builder.error(
            Code.OUT_OF_RANGE,
            f"{path}: elevation {degrees} deg is outside [-90, 90]",
            path=path,
            record_id=record_id,
        )
        return None
    return degrees


def azimuth_deg(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
    unit: str = "deg",
) -> float | None:
    if blank(value):
        return None
    number = optional_float(builder, value, path=path, record_id=record_id)
    if number is None:
        return None
    try:
        degrees = to_degrees(number, unit)
        return normalize_azimuth_deg(degrees)
    except UnitError as exc:
        builder.error(exc.code, f"{path}: {exc}", path=path, record_id=record_id)
        return None


def frequency_hz(
    builder: Builder,
    value: object,
    unit: str,
    *,
    path: str,
    record_id: str | None,
) -> float | None:
    if blank(value):
        return None
    number = optional_float(builder, value, path=path, record_id=record_id)
    if number is None:
        return None
    try:
        hertz = to_hz(number, unit)
    except UnitError as exc:
        builder.error(exc.code, f"{path}: {exc}", path=path, record_id=record_id)
        return None
    if hertz <= 0:
        builder.error(
            Code.OUT_OF_RANGE, f"{path}: frequency must be > 0", path=path, record_id=record_id
        )
        return None
    return hertz


def rate_bps(
    builder: Builder,
    value: object,
    unit: object,
    *,
    path: str,
    record_id: str | None,
) -> float | None:
    if blank(value):
        return None
    if blank(unit) or not isinstance(unit, str):
        builder.error(
            Code.MISSING_FIELD, f"{path} is missing a unit", path=path, record_id=record_id
        )
        return None
    number = optional_float(builder, value, path=path, record_id=record_id)
    if number is None:
        return None
    try:
        bps = to_bps(number, unit)
    except UnitError as exc:
        builder.error(exc.code, f"{path}: {exc}", path=path, record_id=record_id)
        return None
    if bps <= 0:
        builder.error(
            Code.OUT_OF_RANGE, f"{path}: data rate must be > 0", path=path, record_id=record_id
        )
        return None
    return bps


def volume_bytes(
    builder: Builder,
    value: object,
    unit: object,
    *,
    path: str,
    record_id: str | None,
) -> int | None:
    if blank(value):
        return None
    if blank(unit) or not isinstance(unit, str):
        builder.error(
            Code.MISSING_FIELD,
            f"{path} is missing a unit (use B, MB, MiB, or Mbit)",
            path=path,
            record_id=record_id,
        )
        return None
    number = optional_float(builder, value, path=path, record_id=record_id)
    if number is None:
        return None
    try:
        whole, rounded = to_bytes(number, unit)
    except UnitError as exc:
        builder.error(exc.code, f"{path}: {exc}", path=path, record_id=record_id)
        return None
    if rounded:
        builder.warning(
            Code.ROUNDED_QUANTITY,
            f"{path}: {value} {unit} is not an integer number of bytes; rounded to {whole}",
            path=path,
            record_id=record_id,
        )
    return whole


def band(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
) -> RfBand | None:
    token = text(value) if isinstance(value, str) else None
    if value is not None and token is None and not blank(value):
        builder.error(Code.INVALID_TYPE, f"{path} must be a string", path=path, record_id=record_id)
        return None
    if token is None:
        return None
    parsed = parse_band(token)
    if parsed is None:
        builder.warning(
            Code.UNKNOWN_BAND,
            f"{path}: unknown band {token!r}; left unset",
            path=path,
            record_id=record_id,
        )
    return parsed


def polarization(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
) -> Polarization | None:
    token = text(value) if isinstance(value, str) else None
    if value is not None and token is None and not blank(value):
        builder.error(Code.INVALID_TYPE, f"{path} must be a string", path=path, record_id=record_id)
        return None
    if token is None:
        return None
    parsed = parse_polarization(token)
    if parsed is None:
        builder.warning(
            Code.UNKNOWN_POLARIZATION,
            f"{path}: unknown polarization {token!r}; left unset",
            path=path,
            record_id=record_id,
        )
    return parsed


def orbit_regime(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
) -> OrbitRegime | None:
    token = text(value) if isinstance(value, str) else None
    if token is None:
        if not blank(value):
            builder.error(
                Code.INVALID_TYPE, f"{path} must be a string", path=path, record_id=record_id
            )
        return None
    parsed = parse_orbit_regime(token)
    if parsed is None:
        builder.warning(
            Code.UNKNOWN_VALUE,
            f"{path}: unknown orbit regime {token!r}; left unset",
            path=path,
            record_id=record_id,
        )
    return parsed


def catalog_norad(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
) -> int | None:
    return optional_int(builder, value, path=path, record_id=record_id, minimum=1, maximum=999_999)


def catalog_cospar(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str | None,
) -> str | None:
    token = text(value) if isinstance(value, str) else None
    if token is None:
        if not blank(value):
            builder.error(
                Code.INVALID_TYPE, f"{path} must be a string", path=path, record_id=record_id
            )
        return None
    if not cospar_is_plausible(token):
        builder.warning(
            Code.COSPAR_FORMAT,
            (
                f"{path}: {token!r} does not look like an international "
                "designator (YYYY-NNNA); kept as given"
            ),
            path=path,
            record_id=record_id,
        )
    return token


def failure(reason: str | None) -> FailureCategory | None:
    return classify_failure(reason)
