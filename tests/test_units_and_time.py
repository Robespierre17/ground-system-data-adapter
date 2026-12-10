"""Unit and timestamp normalization."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from gsda.timeutil import TimeError, parse_timestamp
from gsda.units import UnitError, normalize_azimuth_deg, to_bps, to_bytes, to_degrees, to_hz


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (28.4, "DEGREE_ANGLE", 28.4),
        (0.5235987755982988, "RADIAN", 30.0),
        (90, "deg", 90.0),
    ],
)
def test_angles_to_degrees(value: float, unit: str, expected: float) -> None:
    assert to_degrees(value, unit) == pytest.approx(expected)


def test_azimuth_wraps_into_a_full_circle() -> None:
    assert normalize_azimuth_deg(-10) == pytest.approx(350)
    assert normalize_azimuth_deg(360) == 0
    assert normalize_azimuth_deg(725) == pytest.approx(5)


def test_frequency_and_rate_use_decimal_si() -> None:
    assert to_hz(8212.5, "MHz") == 8_212_500_000
    assert to_bps(150, "Mbps") == 150_000_000
    assert to_bps(1, "MBps") == 8_000_000
    assert to_bps(2, "Mbit/s") == 2_000_000


def test_volume_distinguishes_bytes_and_bits() -> None:
    assert to_bytes(48.5, "MiB") == (50_855_936, False)
    assert to_bytes(120, "MB") == (120_000_000, False)
    assert to_bytes(960, "Mbit") == (120_000_000, False)
    whole, rounded = to_bytes(1.5, "B")
    assert (whole, rounded) == (2, True)


@pytest.mark.parametrize("unit", ["Mb", "mb", "b"])
def test_ambiguous_volume_units_are_rejected(unit: str) -> None:
    with pytest.raises(UnitError) as caught:
        to_bytes(1, unit)
    assert caught.value.code == "ambiguous_unit"


def test_bad_numbers_and_units() -> None:
    with pytest.raises(UnitError) as caught:
        to_hz(-1, "Hz")
    assert caught.value.code == "out_of_range"
    with pytest.raises(UnitError):
        to_degrees(True, "deg")
    with pytest.raises(UnitError):
        to_bps(1, "furlongs/fortnight")


def test_iso_offset_and_z_become_utc() -> None:
    parsed = parse_timestamp("2027-01-18T03:14:22+01:00")
    assert parsed == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)
    assert parse_timestamp("2027-01-18T02:14:22Z") == parsed


def test_day_of_year_and_local_zone() -> None:
    doy = parse_timestamp("2027-018T02:14:22.000Z")
    local = parse_timestamp("2027-01-18T03:14:22", assume_tz="Europe/Oslo")
    assert doy == local == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)


def test_epoch_seconds_and_milliseconds() -> None:
    assert parse_timestamp(1800418560) == datetime(2027, 1, 20, 4, 16, tzinfo=UTC)
    assert parse_timestamp(1800418560 * 1000) == datetime(2027, 1, 20, 4, 16, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "code"),
    [
        ("2027-01-18T03:14:22", "naive_timestamp"),
        ("2027-366T00:00:00Z", "invalid_timestamp"),
        ("2027-018T02:14:60Z", "invalid_timestamp"),
        (10, "invalid_timestamp"),
        ("not-a-time", "invalid_timestamp"),
        (True, "invalid_type"),
    ],
)
def test_bad_timestamps(value: object, code: str) -> None:
    with pytest.raises(TimeError) as caught:
        parse_timestamp(value)
    assert caught.value.code == code


def test_unknown_zone() -> None:
    with pytest.raises(TimeError) as caught:
        parse_timestamp("2027-01-18T00:00:00", assume_tz="Mars/Olympus")
    assert caught.value.code == "invalid_timezone"
