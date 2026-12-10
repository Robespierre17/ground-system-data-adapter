"""AWS adapter error paths."""

from __future__ import annotations

import json

import pytest
from tests.conftest import NOW

from gsda import ContactStatus, ConversionError, convert
from gsda.codes import Code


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
    with pytest.raises(ConversionError) as arn_only:
        convert("aws-ground-station", _aws(from_arn), now=NOW)
    assert any("not a name" in issue.message for issue in arn_only.value.issues)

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
