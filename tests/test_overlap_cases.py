"""Table-driven overlap cases from the review."""

from __future__ import annotations

from datetime import timedelta

import pytest
from tests.helpers import T0, contact

from gsda import ContactStatus, OverlapDisposition, OverlapKind, detect_overlaps
from gsda.models import GroundStation, StationOutage
from gsda.overlap import assign_pass_groups

SVALBARD = (
    GroundStation(
        id="gs:ksat:svalsat:sg-42",
        name="Svalbard",
        network="ksat",
        site_code="SVALSAT",
        antenna="SG-42",
    ),
    GroundStation(
        id="gs:ccsds:svalsat:sg-42",
        name="Svalbard",
        network="ccsds-simple-schedule",
        site_code="SVALSAT-SG-42",
        antenna="SG-42",
    ),
    GroundStation(
        id="gs:aws:punta",
        name="Punta Arenas 1",
        network="aws-ground-station",
        site_code="punta-arenas-1",
    ),
    GroundStation(
        id="gs:ksat:svalsat:sg-11",
        name="Svalbard",
        network="ksat",
        site_code="SVALSAT",
        antenna="SG-11",
    ),
)


def _at(station_id: str, provider: str, native: str, start_s: int, seconds: int, **kwargs: object):
    band = kwargs.pop("band", "X")
    return contact(
        contact_id=f"{provider}:{native}",
        provider=provider,
        native_id=native,
        station_id=station_id,
        start=T0 + timedelta(seconds=start_s),
        minutes=0,
        planned_los=T0 + timedelta(seconds=start_s + seconds),
        band=band,
        **kwargs,
    )


def test_windows_that_only_touch_do_not_overlap() -> None:
    left = _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 100)
    right = _at("gs:ksat:svalsat:sg-42", "ksat", "b", 100, 100, satellite_id="norad:99902")
    overlaps, _issues = detect_overlaps([left, right], list(SVALBARD))
    assert overlaps == []


@pytest.mark.parametrize(
    ("offset", "duplicate"),
    [(20, True), (21, False)],
)
def test_duplicate_ratio_boundary(offset: int, duplicate: bool) -> None:
    left = _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 100)
    right = _at("gs:ccsds:svalsat:sg-42", "ccsds-simple-schedule", "b", offset, 100)
    overlaps, _issues = detect_overlaps([left, right], list(SVALBARD))
    kinds = {item.kind for item in overlaps}
    if duplicate:
        assert OverlapKind.POSSIBLE_DUPLICATE in kinds
    else:
        assert OverlapKind.POSSIBLE_DUPLICATE not in kinds
        assert OverlapKind.SAME_SPACECRAFT in kinds


def test_three_reports_of_one_pass_are_one_group() -> None:
    contacts = [
        _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 600),
        _at("gs:ccsds:svalsat:sg-42", "ccsds-simple-schedule", "b", 45, 600),
        _at("gs:aws:punta", "aws-ground-station", "c", 0, 600),
    ]
    # The AWS station is a different site, so only the first two are duplicates.
    # A third report at the same site:
    contacts[2] = _at("gs:ksat:svalsat:sg-11", "aws-ground-station", "c", 30, 600)
    overlaps, _issues = detect_overlaps(contacts, list(SVALBARD))
    grouped = assign_pass_groups(contacts, overlaps)
    ids = {item.pass_group_id for item in grouped}
    assert len(ids) == 1


def test_same_site_two_antennas_is_not_a_station_conflict() -> None:
    left = _at(
        "gs:ksat:svalsat:sg-42",
        "ksat",
        "a",
        0,
        200,
        satellite_id="norad:99901",
    )
    right = _at(
        "gs:ksat:svalsat:sg-11",
        "ksat",
        "b",
        20,
        200,
        satellite_id="norad:99902",
    )
    overlaps, _issues = detect_overlaps([left, right], list(SVALBARD))
    assert all(item.kind is not OverlapKind.STATION_CONFLICT for item in overlaps)


def test_two_spacecraft_on_one_antenna_is_a_station_conflict() -> None:
    left = _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 400, satellite_id="norad:99901")
    right = _at(
        "gs:ksat:svalsat:sg-42",
        "ksat",
        "b",
        60,
        400,
        satellite_id="norad:99902",
        setup_start=T0 + timedelta(seconds=30),
        teardown_end=T0 + timedelta(seconds=500),
    )
    overlaps, _issues = detect_overlaps([left, right], list(SVALBARD))
    conflict = next(item for item in overlaps if item.kind is OverlapKind.STATION_CONFLICT)
    assert conflict.disposition is OverlapDisposition.CONFLICT
    assert conflict.overlap_seconds == 370


def test_outage_collision_flags_a_committed_pass() -> None:
    booked = _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 600)
    outage = StationOutage(
        id="out-1",
        provider="ccsds-simple-schedule",
        ground_station_id=booked.ground_station_id,
        start=T0 + timedelta(seconds=100),
        end=T0 + timedelta(seconds=200),
        raw_user="UNALLOCATED",
    )
    overlaps, _issues = detect_overlaps([booked], list(SVALBARD), [outage])
    assert overlaps[0].kind is OverlapKind.OUTAGE_COLLISION
    assert overlaps[0].disposition is OverlapDisposition.CONFLICT


def test_different_bands_are_informational() -> None:
    left = _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 400, band="S")
    right = _at("gs:ksat:svalsat:sg-11", "ksat", "b", 50, 400, band="X")
    overlaps, _issues = detect_overlaps([left, right], list(SVALBARD))
    assert overlaps[0].kind is OverlapKind.SAME_SPACECRAFT
    assert overlaps[0].disposition is OverlapDisposition.INFORMATIONAL


def test_historical_same_band_is_not_a_conflict() -> None:
    left = _at("gs:ksat:svalsat:sg-42", "ksat", "a", 0, 400, status=ContactStatus.COMPLETED)
    right = _at("gs:ksat:svalsat:sg-11", "ksat", "b", 50, 400, status=ContactStatus.FAILED)
    overlaps, _issues = detect_overlaps([left, right], list(SVALBARD))
    assert overlaps[0].disposition is OverlapDisposition.HISTORICAL
