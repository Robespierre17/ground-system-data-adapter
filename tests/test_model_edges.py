"""Model bounds, units, and merge edge cases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from pydantic import ValidationError
from tests.conftest import NOW
from tests.helpers import T0, contact, dataset, satellite

from gsda import (
    ContactStatus,
    ConversionError,
    SchemaVersionError,
    convert,
    detect_overlaps,
    load_dataset,
    merge,
)
from gsda.codes import Code
from gsda.errors import GsdaError
from gsda.models import GroundStation, Overlap, OverlapKind
from gsda.timeutil import TimeError, parse_timestamp
from gsda.units import UnitError, to_bps, to_bytes, to_degrees, to_hz


def test_time_and_unit_corners() -> None:
    aware = datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)
    assert parse_timestamp(aware) == aware
    assert parse_timestamp(datetime(2027, 1, 18, 3, 14, 22), assume_tz="UTC") == datetime(
        2027, 1, 18, 3, 14, 22, tzinfo=UTC
    )
    assert parse_timestamp("1800418560") == datetime(2027, 1, 20, 4, 16, tzinfo=UTC)
    assert parse_timestamp("2027-018T03:14:22+01:00") == aware
    assert parse_timestamp("2027-018T03:14:22", assume_tz="GMT") == datetime(
        2027, 1, 18, 3, 14, 22, tzinfo=UTC
    )
    with pytest.raises(TimeError):
        parse_timestamp("")
    with pytest.raises(TimeError):
        parse_timestamp({"no": "time"})
    with pytest.raises(TimeError):
        parse_timestamp("2027-000T00:00:00Z")
    with pytest.raises(TimeError):
        parse_timestamp("2027-018T03:14:22+99:00")
    assert to_hz(1, "GHz") == 1e9
    assert to_hz(1, "kHz") == 1e3
    assert to_degrees(180, "degrees") == 180
    assert to_bytes(1, "KiB") == (1024, False)
    assert to_bytes(8, "bit") == (1, False)
    assert to_bps(1, "kbit/s") == 1000
    with pytest.raises(UnitError):
        to_bytes(-1, "B")
    with pytest.raises(UnitError):
        to_bps(float("nan"), "bps")
    with pytest.raises(UnitError):
        to_hz(1, "fathom")


def test_model_bounds_and_zero_length_duplicate() -> None:
    with pytest.raises(ValidationError):
        GroundStation(id="g", name="G", network="n", latitude_deg=91)
    with pytest.raises(ValidationError):
        contact(max_elevation_deg=91)
    early = contact(contact_id="a", native_id="a", start=T0, minutes=1)
    later = contact(
        contact_id="b",
        native_id="b",
        start=T0 + timedelta(seconds=60),
        minutes=1,
        status=ContactStatus.FAILED_TO_SCHEDULE,
    )
    overlaps, _issues = detect_overlaps([early, later])
    assert overlaps == []
    with pytest.raises(ValidationError):
        Overlap(
            id="ov",
            kind=OverlapKind.SAME_SPACECRAFT,
            disposition="conflict",
            satellite_id="norad:1",
            contact_ids=["b", "a"],
            start=T0,
            end=T0 + timedelta(seconds=1),
            overlap_seconds=1,
        )


def test_merge_and_load_edges() -> None:
    with pytest.raises(ValueError):
        convert("aws-ground-station", b"{}", now=NOW, duplicate_ratio=-0.1)
    with pytest.raises(ValueError):
        merge([dataset(contact())], now=datetime(2027, 1, 19, 12, 0))
    renamed = satellite(name="AURORA")
    other = dataset(
        contact(contact_id="aws-ground-station:c2", native_id="c2", satellite_id="norad:99901"),
        satellites=[renamed],
    )
    merged = merge([dataset(contact()), other], now=NOW)
    assert any(issue.code == Code.MERGE_SATELLITE_CONFLICT for issue in merged.issues)

    dangling = dataset(contact())
    dangling.satellites = []
    with pytest.raises(ConversionError) as caught:
        merge([dangling], now=NOW)
    assert any(issue.code == Code.INVALID_RECORD for issue in caught.value.issues)

    with pytest.raises(SchemaVersionError):
        load_dataset(b"[]")
    with pytest.raises(SchemaVersionError):
        load_dataset(b'{"schema_version": "0.0.1"}')
    with pytest.raises(GsdaError):
        load_dataset(b'{"schema_version": "1.0.0"}')
    loaded = load_dataset(BytesIO(dataset(contact()).model_dump_json().encode()))
    assert loaded.contacts[0].id == "aws-ground-station:c1"


def test_bad_window_constructor_is_rejected() -> None:
    with pytest.raises(ValidationError):
        contact(minutes=0)
