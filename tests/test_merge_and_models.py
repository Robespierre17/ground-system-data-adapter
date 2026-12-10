"""Canonical invariants, identity merge, and the Helios week timeline."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from tests.conftest import FIXTURES, NOW
from tests.helpers import T0, contact, dataset, satellite

from gsda import (
    ContactStatus,
    ConversionError,
    FailureCategory,
    OverlapKind,
    convert,
    detect_overlaps,
    merge,
)
from gsda.codes import Code
from gsda.models import Contact
from gsda.vocab import classify_failure, normalize_name, parse_band, parse_polarization

AWS = FIXTURES / "aws-ground-station" / "helios-week.json"
KSAT = FIXTURES / "ksat" / "helios-week.csv"
CCSDS = FIXTURES / "ccsds" / "helios-week.xml"


def test_model_rejects_inverted_windows_and_naive_time() -> None:
    with pytest.raises(ValidationError):
        contact(start=T0, minutes=-1)
    with pytest.raises(ValidationError):
        Contact.model_validate(
            {
                "id": "aws-ground-station:c1",
                "provider": "aws-ground-station",
                "provider_contact_id": "c1",
                "satellite_id": "norad:99901",
                "ground_station_id": "gs:aws-ground-station:ohio-1",
                "status": "scheduled",
                "window_kind": "reservation",
                "planned_aos": "2027-01-18T12:00:00",
                "planned_los": "2027-01-18T12:10:00Z",
            }
        )


def test_vocabulary() -> None:
    assert normalize_name("Helios 1") == normalize_name("HELIOS-1")
    assert parse_band("S-band") is not None and parse_band("S-band").value == "S"  # type: ignore[union-attr]
    assert parse_polarization("RIGHT_HAND") is not None
    assert parse_polarization("RIGHT_HAND").value == "RHCP"  # type: ignore[union-attr]
    assert classify_failure("Downlink carrier lock not achieved") is FailureCategory.RF_LOCK
    assert classify_failure("Customer cancelled") is FailureCategory.CUSTOMER
    assert classify_failure(None) is None


def test_cancelled_overlap_is_not_a_conflict_but_a_duplicate_is_flagged() -> None:
    scheduled = contact(contact_id="a", native_id="a", start=T0)
    cancelled = contact(
        contact_id="b",
        native_id="b",
        status=ContactStatus.CANCELLED,
        start=T0 + timedelta(minutes=2),
        minutes=10,
    )
    overlaps, issues = detect_overlaps([scheduled, cancelled])
    assert overlaps == []
    assert issues == []
    duplicate = contact(
        contact_id="c", native_id="c", status=ContactStatus.FAILED_TO_SCHEDULE, start=T0
    )
    overlaps, issues = detect_overlaps([scheduled, duplicate])
    assert overlaps[0].kind is OverlapKind.POSSIBLE_DUPLICATE
    assert issues[0].code == Code.DUPLICATE_STATUS_DISAGREEMENT


def test_available_window_does_not_conflict_with_a_booking() -> None:
    booked = contact()
    available = contact(
        contact_id="avail",
        native_id="avail",
        status=ContactStatus.AVAILABLE,
        start=T0 + timedelta(minutes=2),
    )
    overlaps, _issues = detect_overlaps([booked, available])
    assert overlaps == []


def test_name_joins_a_catalog_record_and_colliding_norads_do_not() -> None:
    named = satellite(norad=99901)
    bare = satellite(norad=99901, id="name:helios1", norad_id=None, name="Helios 1")
    # The bare record has no catalog number; the name still matches.
    bare = bare.model_copy(update={"norad_id": None, "id": "name:helios1"})
    left = dataset(contact(), satellites=[named])
    right = dataset(
        contact(contact_id="ksat:1", provider="ksat", native_id="1", satellite_id="name:helios1"),
        satellites=[bare],
    )
    merged = merge([left, right], now=NOW)
    assert [item.id for item in merged.satellites] == ["norad:99901"]
    assert {item.satellite_id for item in merged.contacts} == {"norad:99901"}

    other = satellite(norad=99902, name="HELIOS-1")
    collided = merge(
        [
            dataset(contact(), satellites=[named]),
            dataset(
                contact(
                    contact_id="other:1",
                    provider="other",
                    native_id="1",
                    satellite_id="norad:99902",
                ),
                satellites=[other],
            ),
        ],
        now=NOW,
    )
    assert {item.norad_id for item in collided.satellites} == {99901, 99902}
    assert any(issue.code == Code.SATELLITE_NAME_COLLISION for issue in collided.issues)


def test_merge_reports_field_conflicts_and_rejects_empty_input() -> None:
    shifted = contact(
        contact_id="aws-ground-station:c2", native_id="c2", start=T0 + timedelta(hours=2)
    )
    left = dataset(contact(), satellites=[satellite(cospar_id="2026-101A")])
    right = dataset(shifted, satellites=[satellite(cospar_id="2026-101B")])
    left.ground_stations[0] = left.ground_stations[0].model_copy(update={"latitude_deg": 1.0})
    right.ground_stations[0] = right.ground_stations[0].model_copy(update={"latitude_deg": 2.0})
    merged = merge([left, right], now=NOW)
    codes = {issue.code for issue in merged.issues}
    assert Code.MERGE_SATELLITE_CONFLICT in codes
    assert Code.MERGE_STATION_CONFLICT in codes
    assert merged.satellites[0].cospar_id == "2026-101A"
    assert merged.ground_stations[0].latitude_deg == 1.0
    with pytest.raises(ConversionError) as caught:
        merge([], now=NOW)
    assert caught.value.issues[0].code == Code.EMPTY_INPUT


def test_merge_refuses_the_same_contact_twice() -> None:
    one = dataset(contact())
    with pytest.raises(ConversionError) as caught:
        merge([one, one], now=NOW)
    assert any(issue.code == Code.DUPLICATE_CONTACT_ID for issue in caught.value.issues)


def test_helios_week_timeline() -> None:
    merged = merge(
        [
            convert("aws-ground-station", AWS, now=NOW),
            convert("ksat", KSAT, now=NOW),
            convert("ccsds-simple-schedule", CCSDS, now=NOW),
        ],
        now=NOW,
    )
    assert merged.kind == "merged_timeline"
    assert merged.schema_version == "1.0.0"
    assert len(merged.satellites) == 2
    assert len(merged.contacts) == 14
    assert len(merged.link_events) == 7
    assert len(merged.ground_stations) == 14
    starts = [item.planned_aos for item in merged.contacts]
    assert starts == sorted(starts)
    kinds = [item.kind for item in merged.overlaps]
    assert kinds.count(OverlapKind.POSSIBLE_DUPLICATE) == 3
    assert kinds.count(OverlapKind.SAME_SPACECRAFT) == 1
    conflict = next(item for item in merged.overlaps if item.kind is OverlapKind.SAME_SPACECRAFT)
    assert conflict.overlap_seconds == 625
    assert conflict.satellite_id == "norad:99901"
    assert {issue.code for issue in merged.issues} == {
        Code.SKIPPED_NON_SPACECRAFT,
        Code.DUPLICATE_STATUS_DISAGREEMENT,
    }
    svalbard = [
        item
        for item in merged.contacts
        if item.planned_aos == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)
    ]
    assert len(svalbard) == 2
    assert {item.provider for item in svalbard} == {"ksat", "ccsds-simple-schedule"}
    # Stations are not unified across networks, even when both mean Svalbard.
    networks = {item.network for item in merged.ground_stations}
    assert networks == {"aws-ground-station", "ksat", "ccsds-simple-schedule"}
