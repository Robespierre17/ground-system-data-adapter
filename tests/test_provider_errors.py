"""KSAT and CCSDS error paths."""

from __future__ import annotations

import pytest
from tests.conftest import NOW

from gsda import ConversionError, convert
from gsda.codes import Code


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
