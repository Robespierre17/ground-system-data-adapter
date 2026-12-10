"""Provider adapters against the synthetic Helios week and small invalid inputs."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from tests.conftest import FIXTURES, NOW

from gsda import ContactStatus, ConversionError, FailureCategory, WindowKind, convert
from gsda.codes import Code

AWS = FIXTURES / "aws-ground-station" / "helios-week.json"
KSAT = FIXTURES / "ksat" / "helios-week.csv"
CCSDS = FIXTURES / "ccsds" / "helios-week.xml"


def test_aws_week_normalizes_status_units_and_extensions() -> None:
    dataset = convert("aws-ground-station", AWS, now=NOW)
    assert dataset.kind == "provider_export"
    assert 99901 in {sat.norad_id for sat in dataset.satellites}
    assert all(sat.name in {"HELIOS-1", "HELIOS-2"} for sat in dataset.satellites)
    failed = [item for item in dataset.contacts if item.status is ContactStatus.FAILED]
    assert failed
    assert failed[0].data_volume_bytes == 0
    assert failed[0].failure_category is FailureCategory.RF_LOCK
    assert failed[0].window_kind is WindowKind.RESERVATION
    assert failed[0].downlink_rate_bps == 320_000_000
    assert any(event.carrier_locked is True for event in dataset.link_events)
    assert dataset.issues == []


def test_aws_requires_start_and_rejects_bad_json_even_when_lenient() -> None:
    with pytest.raises(ConversionError) as caught:
        convert(
            "aws-ground-station", FIXTURES / "aws-ground-station" / "missing-start.json", now=NOW
        )
    assert caught.value.issues[0].code == Code.MISSING_FIELD
    with pytest.raises(ConversionError):
        convert("aws-ground-station", b"{", lenient=True, now=NOW)


def test_aws_lenient_keeps_the_good_contact() -> None:
    payload = {
        "contactList": [
            {
                "contactId": "good",
                "contactStatus": "SCHEDULED",
                "startTime": "2027-01-20T00:00:00Z",
                "endTime": "2027-01-20T00:10:00Z",
                "groundStation": "Ohio 1",
                "tags": {"spacecraft": "HELIOS-1", "noradId": "99901"},
            },
            {
                "contactId": "bad",
                "contactStatus": "SCHEDULED",
                "endTime": "2027-01-20T01:10:00Z",
                "groundStation": "Ohio 1",
                "tags": {"spacecraft": "HELIOS-1"},
            },
        ]
    }
    dataset = convert("aws-ground-station", json.dumps(payload).encode(), lenient=True, now=NOW)
    assert [item.provider_contact_id for item in dataset.contacts] == ["good"]
    assert any(issue.code == Code.MISSING_FIELD for issue in dataset.issues)


def test_aws_unknown_status_is_preserved() -> None:
    payload = {
        "contactList": [
            {
                "contactId": "hold",
                "contactStatus": "HOLDING",
                "startTime": "2027-01-20T00:00:00Z",
                "endTime": "2027-01-20T00:10:00Z",
                "groundStation": "Ohio 1",
                "tags": {"spacecraft": "HELIOS-1", "noradId": "99901"},
            }
        ]
    }
    dataset = convert("aws-ground-station", json.dumps(payload).encode(), now=NOW)
    assert dataset.contacts[0].status is ContactStatus.UNKNOWN
    assert dataset.contacts[0].raw_status == "HOLDING"
    assert dataset.issues[0].code == Code.UNKNOWN_STATUS


def test_ksat_week_converts_local_time_volume_and_actuals() -> None:
    dataset = convert("ksat", KSAT, now=NOW)
    by_id = {item.provider_contact_id: item for item in dataset.contacts}
    rejected = by_id["KS-REJECTED-SNG"]
    assert rejected.status is ContactStatus.FAILED_TO_SCHEDULE
    assert rejected.failure_category is FailureCategory.MASK
    assert rejected.max_elevation_deg == pytest.approx(3.2)
    partials = [item for item in dataset.contacts if item.status is ContactStatus.PARTIAL]
    assert partials
    partial = partials[0]
    assert partial.actual_aos is not None
    duration = (partial.planned_los - partial.planned_aos).total_seconds()
    capacity = partial.downlink_rate_bps * duration / 8
    assert partial.data_volume_bytes / capacity == pytest.approx(0.85, abs=0.01)
    assert any(issue.code == Code.ELEVATION_BELOW_MASK for issue in dataset.issues)


def test_ksat_timezone_hint_is_ignored_when_the_timestamp_has_an_offset() -> None:
    csv = (
        "pass_id,spacecraft_name,station_name,aos,los,booking_status,time_zone\n"
        "KS-1,HELIOS-1,Svalbard,2027-01-18T02:14:22Z,2027-01-18T02:26:08Z,CONFIRMED,Europe/Oslo\n"
    )
    dataset = convert("ksat", csv.encode(), now=NOW)
    assert dataset.contacts[0].planned_aos == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)
    assert dataset.issues[0].code == Code.TIMEZONE_IGNORED


def test_ksat_missing_aos_and_ambiguous_unit() -> None:
    with pytest.raises(ConversionError) as caught:
        convert("ksat", FIXTURES / "ksat" / "missing-aos.csv", now=NOW)
    assert any(issue.code == Code.MISSING_FIELD for issue in caught.value.issues)
    csv = (
        "pass_id,spacecraft_name,station_name,aos,los,booking_status,data_volume,data_volume_unit\n"
        "KS-1,HELIOS-1,Svalbard,2027-01-18T02:14:22Z,2027-01-18T02:26:08Z,CONFIRMED,10,Mb\n"
    )
    with pytest.raises(ConversionError) as ambiguous:
        convert("ksat", csv.encode(), now=NOW)
    assert any(issue.code == Code.AMBIGUOUS_UNIT for issue in ambiguous.value.issues)


def test_ccsds_week_keeps_track_times_and_maintenance() -> None:
    dataset = convert("ccsds-simple-schedule", CCSDS, now=NOW)
    assert dataset.contacts
    assert all(item.window_kind is WindowKind.BEGINNING_OF_TRACK for item in dataset.contacts)
    assert all(item.actual_aos is None for item in dataset.contacts)
    assert dataset.station_outages
    assert dataset.station_outages[0].raw_user == "UNALLOCATED"
    singapore = next(item for item in dataset.contacts if "tentative" in item.provider_contact_id)
    assert singapore.commitment.value == "tentative"


def test_ccsds_bad_time_and_doctype() -> None:
    with pytest.raises(ConversionError) as bad:
        convert("ccsds-simple-schedule", FIXTURES / "ccsds" / "bad-time.xml", now=NOW)
    assert any(issue.code == Code.INVALID_TIMESTAMP for issue in bad.value.issues)
    with pytest.raises(ConversionError) as doctype:
        convert("ccsds-simple-schedule", FIXTURES / "ccsds" / "doctype.xml", lenient=True, now=NOW)
    assert doctype.value.issues[0].code == Code.PARSE_ERROR


def test_ccsds_extension_fields_and_provider_maintenance() -> None:
    xml = """<?xml version="1.0"?>
    <SimpleSchedule>
      <header>
        <startTime>2027-01-18T00:00:00Z</startTime>
        <endTime>2027-01-18T06:00:00Z</endTime>
      </header>
      <ScheduledPackage scheduledPackageId="pkg-early">
        <user>HELIOS-1</user>
        <noradId>99901</noradId>
        <ScheduledActivity scheduledActivityId="early">
          <activityStatus>COMMITTED</activityStatus>
          <apertureRef>SVALSAT-SG42</apertureRef>
          <beginningOfTrack>2027-01-17T23:00:00Z</beginningOfTrack>
          <endOfTrack>2027-01-17T23:10:00Z</endOfTrack>
          <band>Ka</band>
          <polarization>LEFT_HAND</polarization>
          <downlinkFrequencyMHz>26000</downlinkFrequencyMHz>
        </ScheduledActivity>
      </ScheduledPackage>
      <ScheduledPackage scheduledPackageId="pkg-maint">
        <user>PROVIDER-CSSS</user>
        <ScheduledActivity scheduledActivityId="maint">
          <activityStatus>UNAVAILABLE</activityStatus>
          <apertureRef>SVALSAT-SG42</apertureRef>
          <beginningOfTrack>2027-01-18T04:00:00Z</beginningOfTrack>
          <endOfTrack>2027-01-18T05:00:00Z</endOfTrack>
        </ScheduledActivity>
      </ScheduledPackage>
    </SimpleSchedule>
    """
    dataset = convert("ccsds-simple-schedule", xml.encode(), now=NOW)
    assert len(dataset.contacts) == 1
    contact = dataset.contacts[0]
    assert contact.band is not None and contact.band.value == "Ka"
    assert contact.polarization is not None and contact.polarization.value == "LHCP"
    assert contact.downlink_frequency_hz == 26_000_000_000
    assert {issue.code for issue in dataset.issues} == {Code.OUTSIDE_SCHEDULE_WINDOW}
    assert len(dataset.station_outages) == 1
    assert dataset.station_outages[0].raw_user == "PROVIDER-CSSS"


def test_unknown_provider() -> None:
    from gsda import UnknownProviderError

    with pytest.raises(UnknownProviderError):
        convert("leaf-space", b"{}", now=NOW)
