"""Parse provider timestamps and return timezone-aware UTC datetimes.

Accepted forms:

* ISO-8601, including a ``Z`` suffix or a numeric offset (``2027-01-18T03:14:22+01:00``)
* CCSDS ASCII Time Code B day-of-year (``2027-018T02:14:22.000Z``)
* Unix seconds in ``[1e9, 1e11)`` or Unix milliseconds in ``[1e12, 1e14)``

Naive timestamps are accepted only when the caller passes ``assume_tz``
(an IANA name, or ``UTC`` / ``Z`` / ``GMT``). Leap-second ``:60`` tokens are
rejected; v1 does not preserve leap seconds.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DOY = re.compile(
    r"^(?P<year>\d{4})-(?P<doy>\d{3})T"
    r"(?P<h>\d{2}):(?P<m>\d{2}):(?P<s>\d{2})"
    r"(?P<frac>\.\d+)?"
    r"(?P<tz>Z|[+-]\d{2}:\d{2})?$",
    re.IGNORECASE,
)
_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
_OFFSET_SUFFIX = re.compile(r"[+-]\d{2}:\d{2}$")


class TimeError(ValueError):
    """A timestamp could not be normalized to UTC."""

    def __init__(self, message: str, *, code: str = "invalid_timestamp") -> None:
        super().__init__(message)
        self.code = code


def load_zone(name: str) -> tzinfo:
    """Resolve an IANA time zone name. ``UTC``, ``Z``, and ``GMT`` are UTC."""
    key = name.strip()
    if not key:
        raise TimeError("time zone name is empty", code="invalid_timezone")
    if key.casefold() in {"utc", "z", "gmt"}:
        return UTC
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise TimeError(f"unknown time zone {name!r}", code="invalid_timezone") from exc


def has_explicit_offset(value: object) -> bool:
    """True when ``value`` already carries an offset, ``Z``, or an epoch number."""
    if isinstance(value, bool):
        return False
    if isinstance(value, datetime):
        return value.tzinfo is not None and value.utcoffset() is not None
    if isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return False
        if _NUMBER.match(text):
            return True
        if text.endswith(("Z", "z")):
            return True
        return _OFFSET_SUFFIX.search(text) is not None
    return False


def timezone_offset_matches(moment: datetime, zone_name: str) -> bool:
    """True when ``moment``'s offset equals ``zone_name``'s offset at that instant."""
    zone = load_zone(zone_name)
    return moment.utcoffset() == moment.astimezone(zone).utcoffset()


def parse_timestamp(value: object, *, assume_tz: str | None = None) -> datetime:
    """Parse ``value`` and return an aware UTC datetime."""
    if isinstance(value, bool):
        raise TimeError("timestamp must not be a boolean", code="invalid_type")
    if isinstance(value, datetime):
        return _finish_datetime(value, assume_tz)
    if isinstance(value, (int, float)):
        return _from_epoch(float(value))
    if not isinstance(value, str):
        raise TimeError(
            f"timestamp must be a string or number, got {type(value).__name__}",
            code="invalid_type",
        )
    text = value.strip()
    if not text:
        raise TimeError("timestamp is empty", code="missing_field")
    if _NUMBER.match(text):
        return _from_epoch(float(text))
    doy = _DOY.match(text)
    if doy is not None:
        return _from_doy(doy, assume_tz)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError as exc:
        raise TimeError(f"could not parse timestamp {value!r}") from exc
    return _finish_datetime(parsed, assume_tz)


def _finish_datetime(value: datetime, assume_tz: str | None) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        if assume_tz is None:
            raise TimeError(
                "timestamp has no timezone; provide an offset or a time zone",
                code="naive_timestamp",
            )
        value = value.replace(tzinfo=load_zone(assume_tz))
    return value.astimezone(UTC)


def _from_epoch(number: float) -> datetime:
    if not math.isfinite(number):
        raise TimeError("timestamp is not finite", code="invalid_number")
    if 1e9 <= number < 1e11:
        seconds = number
    elif 1e12 <= number < 1e14:
        seconds = number / 1000.0
    else:
        raise TimeError(
            "numeric timestamps must be Unix seconds (1e9 <= n < 1e11) "
            "or milliseconds (1e12 <= n < 1e14)",
            code="invalid_timestamp",
        )
    return datetime.fromtimestamp(seconds, tz=UTC)


def _from_doy(match: re.Match[str], assume_tz: str | None) -> datetime:
    year = int(match.group("year"))
    doy = int(match.group("doy"))
    hour = int(match.group("h"))
    minute = int(match.group("m"))
    second = int(match.group("s"))
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        raise TimeError(
            (
                f"invalid clock time {hour:02d}:{minute:02d}:{second:02d}; "
                "leap seconds are not accepted"
            ),
            code="invalid_timestamp",
        )
    micros = _microseconds(match.group("frac"))
    stamp = datetime(year, 1, 1) + timedelta(
        days=doy - 1,
        hours=hour,
        minutes=minute,
        seconds=second,
        microseconds=micros,
    )
    if doy < 1 or stamp.year != year:
        raise TimeError(f"day-of-year {doy} is not valid in {year}", code="invalid_timestamp")
    tz_token = match.group("tz")
    if tz_token is None:
        if assume_tz is None:
            raise TimeError(
                f"timestamp {match.group(0)!r} has no timezone; provide an offset or a time zone",
                code="naive_timestamp",
            )
        aware = stamp.replace(tzinfo=load_zone(assume_tz))
    elif tz_token in {"Z", "z"}:
        aware = stamp.replace(tzinfo=UTC)
    else:
        sign = 1 if tz_token[0] == "+" else -1
        hours = int(tz_token[1:3])
        minutes = int(tz_token[4:6])
        if hours > 23 or minutes > 59:
            raise TimeError(f"invalid timezone offset {tz_token}", code="invalid_timezone")
        aware = stamp.replace(tzinfo=timezone(sign * timedelta(hours=hours, minutes=minutes)))
    return aware.astimezone(UTC)


def _microseconds(frac: str | None) -> int:
    if not frac:
        return 0
    digits = frac[1:7].ljust(6, "0")
    return int(digits)
