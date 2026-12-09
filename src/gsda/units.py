"""Normalize provider quantities to the canonical SI units.

Rates use decimal SI (1 Mbps = 1e6 bit/s), which is the RF link-rate convention.
Data volume accepts decimal bytes (MB), binary bytes (MiB), and explicit bit
units (Mbit). The tokens ``Mb`` and ``mb`` are rejected: case-folding cannot
tell megabits from megabytes.
"""

from __future__ import annotations

import math

_DECIMAL_PREFIX: dict[str, float] = {
    "": 1.0,
    "k": 1e3,
    "m": 1e6,
    "g": 1e9,
    "t": 1e12,
}

_BINARY_BYTES: dict[str, float] = {
    "kib": 1024.0,
    "mib": 1024.0**2,
    "gib": 1024.0**3,
    "tib": 1024.0**4,
}

_BINARY_BITS: dict[str, float] = {
    "kibit": 1024.0,
    "mibit": 1024.0**2,
    "gibit": 1024.0**3,
    "tibit": 1024.0**4,
}

_ANGLE = {
    "deg": "deg",
    "degree": "deg",
    "degrees": "deg",
    "degree_angle": "deg",
    "rad": "rad",
    "radian": "rad",
    "radians": "rad",
}

_FREQ = {"hz": 1.0, "khz": 1e3, "mhz": 1e6, "ghz": 1e9}


class UnitError(ValueError):
    """A quantity could not be normalized."""

    def __init__(self, message: str, *, code: str = "invalid_unit") -> None:
        super().__init__(message)
        self.code = code


def _finite(value: object, *, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise UnitError(
            f"{what} must be a number, got {type(value).__name__}", code="invalid_number"
        )
    number = float(value)
    if not math.isfinite(number):
        raise UnitError(f"{what} must be finite", code="invalid_number")
    return number


def _compact(unit: str) -> str:
    return unit.strip().replace(" ", "")


def to_degrees(value: object, unit: str) -> float:
    """Convert an angle to degrees."""
    number = _finite(value, what="angle")
    key = _ANGLE.get(_compact(unit).casefold().replace(" ", ""))
    if key is None:
        raise UnitError(f"unsupported angle unit {unit!r}; expected deg or rad")
    if key == "rad":
        return math.degrees(number)
    return number


def normalize_azimuth_deg(degrees: float) -> float:
    """Wrap an azimuth into ``[0, 360)``."""
    number = _finite(degrees, what="azimuth")
    wrapped = number % 360.0
    if wrapped < 0.0:
        wrapped += 360.0
    if wrapped == 360.0:
        return 0.0
    return 0.0 if wrapped == 0.0 else wrapped


def to_hz(value: object, unit: str) -> float:
    """Convert a frequency to hertz."""
    number = _finite(value, what="frequency")
    factor = _FREQ.get(_compact(unit).casefold())
    if factor is None:
        raise UnitError(f"unsupported frequency unit {unit!r}; expected Hz, kHz, MHz, or GHz")
    if number < 0:
        raise UnitError("frequency must be >= 0", code="out_of_range")
    return number * factor


def to_bps(value: object, unit: str) -> float:
    """Convert a data rate to bits per second.

    A lowercase ``b`` means bits (``Mbps``). An uppercase ``B`` means bytes
    (``MBps``, ``MB/s``) and is multiplied by 8.
    """
    number = _finite(value, what="data rate")
    if number < 0:
        raise UnitError("data rate must be >= 0", code="out_of_range")
    compact = _compact(unit)
    folded = compact.casefold()
    factor = _rate_factor(compact, folded, unit)
    return number * factor


def _rate_factor(compact: str, folded: str, original: str) -> float:
    if folded.endswith(("bit/s", "bits/s")):
        suffix = "bits/s" if folded.endswith("bits/s") else "bit/s"
        return _prefix_factor(folded[: -len(suffix)], original)
    for suffix in ("bps", "b/s"):
        if folded.endswith(suffix):
            marker = compact[-len(suffix)]
            prefix = folded[: -len(suffix)]
            scale = _prefix_factor(prefix, original)
            if marker == "B":
                return scale * 8.0
            if marker == "b":
                return scale
            break
    raise UnitError(
        f"unsupported data-rate unit {original!r}; expected Mbps, Mbit/s, or MBps (bytes/s)"
    )


def _prefix_factor(prefix: str, original: str) -> float:
    try:
        return _DECIMAL_PREFIX[prefix]
    except KeyError as exc:
        raise UnitError(f"unsupported SI prefix in unit {original!r}") from exc


def to_bytes(value: object, unit: str) -> tuple[int, bool]:
    """Convert a data volume to bytes.

    Returns ``(bytes, rounded)``. Bit-based units are divided by 8 and rounded
    to the nearest byte. ``MB`` is decimal megabytes; ``MiB`` is mebibytes;
    ``Mbit`` is decimal megabits. ``Mb`` and ``mb`` raise ``ambiguous_unit``.
    """
    number = _finite(value, what="data volume")
    raw = _volume_bytes(number, unit)
    if raw < 0:
        raise UnitError("data volume must be >= 0", code="out_of_range")
    whole = round(raw)
    tolerance = max(1e-6, abs(raw) * 1e-9)
    return whole, abs(raw - whole) > tolerance


def _volume_bytes(number: float, unit: str) -> float:
    compact = _compact(unit)
    folded = compact.casefold()
    if folded in _BINARY_BYTES:
        return number * _BINARY_BYTES[folded]
    if folded in _BINARY_BITS:
        return number * _BINARY_BITS[folded] / 8.0
    if folded in {"bit", "bits"}:
        return number / 8.0
    if folded.endswith(("bit", "bits")):
        suffix_len = 4 if folded.endswith("bits") else 3
        prefix = folded[:-suffix_len]
        return number * _prefix_factor(prefix, unit) / 8.0
    if folded in {"byte", "bytes"}:
        return number
    if compact.endswith("B"):
        return number * _prefix_factor(compact[:-1].casefold(), unit)
    if folded in {"b", "kb", "mb", "gb", "tb"}:
        raise UnitError(
            f"data-volume unit {unit!r} is ambiguous; use MB for megabytes or Mbit for megabits",
            code="ambiguous_unit",
        )
    raise UnitError(
        f"unsupported data-volume unit {unit!r}; "
        "expected B, MB, MiB, Mbit, or another documented prefix"
    )
