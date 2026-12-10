"""Error paths, unit corners, and merge edge cases."""

from __future__ import annotations

import json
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


def _aws(contact: dict[str, object], **top: object) -> bytes:
    payload: dict[str, object] = {"contactList": [contact], **top}
    return json.dumps(payload).encode()


def _base(**overrides: object) -> dict[str, object]:
    contact: dict[str, object] = {
        "contactId": "c1",
        "contactStatus": "SCHEDULED",
        "startTime": "2027-01-20T00:00:00Z",
        "endTime": "2027-01-20T00:10:00Z",
        "groundStation": "Ohio 1",
        "tags": {"spacecraft": "HELIOS-1", "noradId": "99901", "cosparId": "2026-101A"},
    }
    contact.update(overrides)
    return contact


def test_aws_structural_failures() -> None:
    cases = [
        b"\xff",
        b"<!DOCTYPE note>",
        b"123",
        b'{"linkSamples": []}',
        b'{"contactList": {}}',
    ]
    for raw in cases:
        with pytest.raises(ConversionError) as caught:
            convert("aws-ground-station", raw, lenient=True, now=NOW)
        assert caught.value.issues[0].severity.value == "error"


def test_aws_record_errors_and_extensions() -> None:
    inverted = _base(endTime="2027-01-19T00:00:00Z")
    with pytest.raises(ConversionError):
        convert("aws-ground-station", _aws(inverted), now=NOW)

    missing_station = _base()
    del missing_station["groundStation"]
    with pytest.raises(ConversionError) as missing:
        convert("aws-ground-station", _aws(missing_station), now=NOW)
    assert any(issue.code == Code.MISSING_FIELD for issue in missing.value.issues)

    bad_tags = _base(tags=["nope"])
    with pytest.raises(ConversionError):
        convert("aws-ground-station", _aws(bad_tags), now=NOW)

    nameless = _base(tags={})
    del nameless["tags"]
    with pytest.raises(ConversionError):
        convert("aws-ground-station", _aws(nameless), now=NOW)

    from_arn = _base(
        tags={},
        satelliteArn="arn:aws:groundstation:us-east-2:123456789012:satellite/helios-1",
    )
    named = convert("aws-ground-station", _aws(from_arn), now=NOW)
    assert named.satellites[0].name == "helios-1"

    odd_cospar = _base(tags={"spacecraft": "HELIOS-1", "cosparId": "not-a-designator"})
    warned = convert("aws-ground-station", _aws(odd_cospar), now=NOW)
    assert warned.issues[0].code == Code.COSPAR_FORMAT
    assert warned.satellites[0].cospar_id == "not-a-designator"

    high = _base(maximumElevation={"unit": "DEGREE_ANGLE", "value": 120})
    with pytest.raises(ConversionError) as elevation:
        convert("aws-ground-station", _aws(high), now=NOW)
    assert any(issue.code == Code.OUT_OF_RANGE for issue in elevation.value.issues)

    summary = _base(
        downlinkSummary={
            "band": "not-a-band",
            "polarization": "RIGHT_HAND",
            "centerFrequency": {"value": 8212.5, "units": "MHz"},
            "downlinkRate": {"value": 10, "units": "Mbps"},
            "bytesReceived": {"value": 2, "units": "MiB"},
            "decodedFrameCount": 3,
        }
    )
    extended = convert("aws-ground-station", _aws(summary), now=NOW)
    assert extended.contacts[0].data_volume_bytes == 2 * 1024 * 1024
    assert any(issue.code == Code.UNKNOWN_BAND for issue in extended.issues)

    fractional = _base(downlinkSummary={"bytesReceived": 1.5})
    rounded = convert("aws-ground-station", _aws(fractional), now=NOW)
    assert rounded.contacts[0].data_volume_bytes == 2
    assert any(issue.code == Code.ROUNDED_QUANTITY for issue in rounded.issues)

    with pytest.raises(ConversionError):
        convert(
            "aws-ground-station",
            _aws(_base(downlinkSummary={"bytesReceived": -5})),
            now=NOW,
        )
    with pytest.raises(ConversionError):
        convert(
            "aws-ground-station",
            _aws(_base(downlinkSummary="nope")),
            now=NOW,
        )
    with pytest.raises(ConversionError):
        convert(
            "aws-ground-station",
            _aws(_base(downlinkSummary={"centerFrequency": 8212.5})),
            now=NOW,
        )
    with pytest.raises(ConversionError):
        convert(
            "aws-ground-station",
            _aws(_base(downlinkSummary={"downlinkRate": 10})),
            now=NOW,
        )

    bare = json.dumps([_base(contactStatus="PASS")]).encode()
    in_pass = convert("aws-ground-station", bare, now=NOW)
    assert in_pass.contacts[0].status is ContactStatus.IN_PROGRESS

    regions = {
        "contactList": [
            _base(
                contactId="a",
                region="us-east-2",
                tags={
                    "spacecraft": "HELIOS-1",
                    "noradId": "99901",
                    "operator": "Helios Imaging",
                },
            ),
            _base(
                contactId="b",
                region="eu-north-1",
                startTime="2027-01-20T02:00:00Z",
                endTime="2027-01-20T02:10:00Z",
                tags={"spacecraft": "HELIOS-1", "noradId": "99901", "operator": "Other Ops"},
            ),
        ],
        "linkSamples": "nope",
        "extra": True,
    }
    with pytest.raises(ConversionError) as conflict:
        convert("aws-ground-station", json.dumps(regions).encode(), now=NOW)
    codes = {issue.code for issue in conflict.value.issues}
    assert Code.STATION_FIELD_CONFLICT in codes
    assert Code.SATELLITE_FIELD_CONFLICT in codes
    assert Code.INVALID_TYPE in codes
    assert Code.UNKNOWN_FIELD in codes


def test_aws_link_sample_errors() -> None:
    good = _base()
    payload = {
        "contactList": [good, good | {"contactId": "c1"}],
        "linkSamples": [
            "nope",
            {"timestamp": "2027-01-20T00:01:00Z"},
            {"contactId": "missing", "timestamp": "2027-01-20T00:01:00Z"},
            {
                "contactId": "c1",
                "timestamp": "2027-01-20T00:01:00Z",
                "elevation": 10,
                "azimuth": {"value": -10, "unit": "deg"},
                "carrierLock": "yes",
                "kind": "nope",
                "bitErrorRate": 2,
            },
        ],
    }
    with pytest.raises(ConversionError) as caught:
        convert("aws-ground-station", json.dumps(payload).encode(), now=NOW)
    codes = {issue.code for issue in caught.value.issues}
    assert Code.DUPLICATE_CONTACT_ID in codes
    assert Code.ORPHAN_LINK_EVENT in codes
    assert Code.INVALID_TYPE in codes


def test_ksat_edges() -> None:
    header = "pass_id,spacecraft_name,station_name,aos,los,booking_status"
    ok = f"{header}\nKS-1,HELIOS-1,Svalbard,2027-01-18T02:14:22Z,2027-01-18T02:26:08Z,REQUESTED\n"
    requested = convert("ksat", ok.encode(), now=NOW)
    assert requested.contacts[0].commitment.value == "tentative"

    for raw in (b"", b"<!DOCTYPE csv>", b"\xff", b"pass_id\n"):
        with pytest.raises(ConversionError):
            convert("ksat", raw, lenient=True, now=NOW)

    only_header = convert("ksat", f"{header}\n".encode(), now=NOW)
    assert only_header.contacts == []
    assert only_header.issues[0].code == Code.EMPTY_SCHEDULE

    extra = (
        f"{header},notes\n"
        "KS-1,HELIOS-1,Svalbard,2027-01-18T02:14:22Z,2027-01-18T02:26:08Z,CONFIRMED,hello\n"
    )
    noted = convert("ksat", extra.encode(), now=NOW)
    assert noted.issues[0].code == Code.UNKNOWN_FIELD

    wide = (
        f"{header}\n"
        "KS-1,HELIOS-1,Svalbard,2027-01-18T02:14:22Z,2027-01-18T02:26:08Z,CONFIRMED,too,many\n"
    )
    with pytest.raises(ConversionError) as wide_error:
        convert("ksat", wide.encode(), now=NOW)
    assert any(issue.code == Code.INVALID_RECORD for issue in wide_error.value.issues)

    with pytest.raises(ConversionError):
        convert(
            "ksat",
            (
                b"pass_id,spacecraft_name,station_name,aos,los,booking_status,result,"
                b"latitude_deg,max_elevation_deg,actual_aos,actual_los,data_volume,data_volume_unit\n"
                b"KS-1,HELIOS-1,Svalbard,2027-01-18T03:00:00Z,2027-01-18T02:00:00Z,CONFIRMED,FAILED,"
                b"95,120,2027-01-18T03:00:00Z,2027-01-18T02:00:00Z,1.2,B\n"
            ),
            now=NOW,
        )

    with pytest.raises(ConversionError) as naive:
        convert(
            "ksat",
            (
                b"pass_id,spacecraft_name,station_code,aos,los,booking_status\n"
                b"KS-2,HELIOS-1,SVALSAT,2027-01-18T02:14:22,2027-01-18T02:26:08,CANCELLED\n"
            ),
            now=NOW,
        )
    assert any(issue.code == Code.NAIVE_TIMESTAMP for issue in naive.value.issues)

    with pytest.raises(ConversionError) as locked:
        convert(
            "ksat",
            (
                b"pass_id,spacecraft_name,station_name,aos,los,booking_status,result,"
                b"data_volume,data_volume_unit,norad_id,cospar_id\n"
                b"KS-3,HELIOS-1,Svalbard,2027-01-18T02:14:22Z,2027-01-18T02:26:08Z,CONFIRMED,NO_LOCK,"
                b"1.2,B,0,nope\n"
            ),
            now=NOW,
        )
    assert any(issue.code == Code.OUT_OF_RANGE for issue in locked.value.issues)
    assert any(issue.code == Code.ROUNDED_QUANTITY for issue in locked.value.issues)


def test_ccsds_edges() -> None:
    for raw in (b"\xff", b"<not xml", b"<Other/>", b"<!DOCTYPE SimpleSchedule><SimpleSchedule/>"):
        with pytest.raises(ConversionError):
            convert("ccsds-simple-schedule", raw, lenient=True, now=NOW)

    empty = convert("ccsds-simple-schedule", b"<SimpleSchedule/>", now=NOW)
    assert empty.contacts == []
    assert empty.issues[0].code == Code.EMPTY_SCHEDULE

    missing_user = b"""
    <SimpleSchedule>
      <ScheduledPackage scheduledPackageId="p"/>
    </SimpleSchedule>
    """
    with pytest.raises(ConversionError):
        convert("ccsds-simple-schedule", missing_user, now=NOW)

    no_activity = b"""
    <SimpleSchedule>
      <ScheduledPackage scheduledPackageId="p"><user>HELIOS-1</user></ScheduledPackage>
    </SimpleSchedule>
    """
    with pytest.raises(ConversionError):
        convert("ccsds-simple-schedule", no_activity, now=NOW)

    broken = b"""
    <SimpleSchedule>
      <header>
        <startTime>later</startTime>
        <endTime>2027-01-18T00:00:00Z</endTime>
      </header>
      <ScheduledPackage scheduledPackageId="p">
        <user>HELIOS-1</user>
        <noradId>nope</noradId>
        <ScheduledActivity scheduledActivityId="a">
          <activityStatus>MAYBE</activityStatus>
          <beginningOfTrack>2027-01-18T00:00:00Z</beginningOfTrack>
          <endOfTrack>2027-01-18T00:00:00Z</endOfTrack>
        </ScheduledActivity>
      </ScheduledPackage>
    </SimpleSchedule>
    """
    with pytest.raises(ConversionError) as caught:
        convert("ccsds-simple-schedule", broken, now=NOW)
    codes = {issue.code for issue in caught.value.issues}
    assert Code.INVALID_TIMESTAMP in codes
    assert Code.UNKNOWN_STATUS in codes
    assert Code.INVALID_RECORD in codes or Code.INVALID_NUMBER in codes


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
    overlaps, issues = detect_overlaps([early, later])
    assert overlaps[0].kind is OverlapKind.POSSIBLE_DUPLICATE
    assert overlaps[0].overlap_seconds == 0
    assert issues[0].code == Code.DUPLICATE_STATUS_DISAGREEMENT
    with pytest.raises(ValidationError):
        Overlap(
            id="ov",
            kind=OverlapKind.SAME_SPACECRAFT,
            satellite_id="norad:1",
            contact_ids=["b", "a"],
            start=T0,
            end=T0,
            overlap_seconds=0,
        )


def test_merge_and_load_edges() -> None:
    with pytest.raises(ValueError):
        convert("aws-ground-station", b"{}", now=NOW, duplicate_tolerance=timedelta(seconds=-1))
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
