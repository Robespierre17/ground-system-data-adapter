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
    assert len(dataset.contacts) == 6
    assert len(dataset.link_events) == 7
    assert {sat.norad_id for sat in dataset.satellites} == {99901, 99902}
    ohio = next(item for item in dataset.contacts if item.provider_contact_id.startswith("1111"))
    assert ohio.status is ContactStatus.FAILED
    assert ohio.failure_category is FailureCategory.RF_LOCK
    assert ohio.window_kind is WindowKind.RESERVATION
    assert ohio.actual_aos is None
    assert ohio.data_volume_bytes == 0
    assert ohio.downlink_frequency_hz == 8_212_500_000
    assert ohio.downlink_rate_bps == 150_000_000
    assert ohio.visibility_start == datetime(2027, 1, 18, 11, 40, 30, tzinfo=UTC)
    assert ohio.setup_start == datetime(2027, 1, 18, 11, 38, 6, tzinfo=UTC)
    punta = next(item for item in dataset.contacts if item.provider_contact_id.startswith("2222"))
    assert punta.status is ContactStatus.COMPLETED
    assert punta.data_volume_bytes == 1_929_379_840
    assert punta.decoded_frame_count == 184220
    stockholm = next(
        item for item in dataset.contacts if item.provider_contact_id.startswith("3333")
    )
    assert stockholm.planned_aos == datetime(2027, 1, 20, 4, 16, tzinfo=UTC)
    assert stockholm.planned_los == datetime(2027, 1, 20, 4, 27, 30, tzinfo=UTC)
    assert stockholm.max_elevation_deg == pytest.approx(30.0)
    hawaii = next(item for item in dataset.contacts if item.provider_contact_id.startswith("5555"))
    assert hawaii.status is ContactStatus.CANCELLED
    assert hawaii.failure_category is FailureCategory.CUSTOMER
    cape = next(item for item in dataset.contacts if item.provider_contact_id.startswith("6666"))
    assert cape.raw_status == "AWS_CANCELLED"
    assert cape.failure_category is FailureCategory.SCHEDULING
    locked = [event for event in dataset.link_events if event.carrier_locked is True]
    assert len(locked) == 3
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
                "satelliteArn": "arn:aws:groundstation:us-east-2:123456789012:satellite/helios-1",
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
    svalbard = by_id["KS-2027-01482"]
    assert svalbard.planned_aos == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)
    assert svalbard.planned_los == datetime(2027, 1, 18, 2, 26, 8, tzinfo=UTC)
    assert svalbard.status is ContactStatus.COMPLETED
    assert svalbard.data_volume_bytes == 50_855_936
    assert svalbard.window_kind is WindowKind.SCHEDULED_AOS
    assert svalbard.uplink_frequency_hz == 2_071_875_000
    troll = by_id["KS-2027-01490"]
    assert troll.status is ContactStatus.PARTIAL
    assert troll.actual_aos == datetime(2027, 1, 18, 9, 2, 14, tzinfo=UTC)
    assert troll.data_volume_bytes == 120_000_000
    assert troll.failure_category is FailureCategory.NO_FRAMES
    assert troll.downlink_rate_bps == 150_000_000
    rejected = by_id["KS-2027-01510"]
    assert rejected.status is ContactStatus.FAILED_TO_SCHEDULE
    assert rejected.failure_category is FailureCategory.MASK
    future = by_id["KS-2027-01522"]
    assert future.status is ContactStatus.SCHEDULED
    assert future.commitment.value == "committed"
    assert dataset.issues == []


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


def test_ccsds_week_uses_track_times_and_skips_unallocated() -> None:
    dataset = convert("ccsds-simple-schedule", CCSDS, now=NOW)
    assert len(dataset.contacts) == 3
    svalbard = next(item for item in dataset.contacts if "svalbard" in item.provider_contact_id)
    assert svalbard.planned_aos == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)
    assert svalbard.window_kind is WindowKind.BEGINNING_OF_TRACK
    assert svalbard.actual_aos is None
    assert svalbard.band is None
    assert svalbard.service_type == "TELEMETRY"
    assert svalbard.orbit_number == 18432
    assert svalbard.commitment.value == "committed"
    singapore = next(item for item in dataset.contacts if "singapore" in item.provider_contact_id)
    assert singapore.commitment.value == "tentative"
    assert singapore.status is ContactStatus.SCHEDULED
    assert {issue.code for issue in dataset.issues} == {Code.SKIPPED_NON_SPACECRAFT}
    assert "not a spacecraft" in dataset.issues[0].message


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
    assert {issue.code for issue in dataset.issues} == {
        Code.OUTSIDE_SCHEDULE_WINDOW,
        Code.SKIPPED_NON_SPACECRAFT,
    }


def test_unknown_provider() -> None:
    from gsda import UnknownProviderError

    with pytest.raises(UnknownProviderError):
        convert("leaf-space", b"{}", now=NOW)
