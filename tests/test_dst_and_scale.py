"""DST gaps, ambiguous local times, and GPS time scale."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from tests.conftest import NOW

from gsda import convert
from gsda.timeutil import TimeError, parse_timestamp


@pytest.mark.parametrize(
    "value",
    ["2027-03-28T02:30:00", "2027-087T02:30:00"],
)
def test_oslo_spring_gap_is_rejected(value: str) -> None:
    with pytest.raises(TimeError) as caught:
        parse_timestamp(value, assume_tz="Europe/Oslo")
    assert caught.value.code == "nonexistent_local_time"


def test_oslo_autumn_overlap_is_rejected() -> None:
    with pytest.raises(TimeError) as caught:
        parse_timestamp("2027-10-31T02:30:00", assume_tz="Europe/Oslo")
    assert caught.value.code == "ambiguous_local_time"


def test_january_oslo_wall_time_still_converts() -> None:
    parsed = parse_timestamp("2027-01-18T03:14:22", assume_tz="Europe/Oslo")
    assert parsed == datetime(2027, 1, 18, 2, 14, 22, tzinfo=UTC)


def test_gps_time_scale_subtracts_eighteen_seconds() -> None:
    payload = {
        "timeScale": "gps",
        "contactList": [
            {
                "contactId": "gps-1",
                "contactStatus": "SCHEDULED",
                "startTime": "2027-01-18T00:00:18Z",
                "endTime": "2027-01-18T00:10:18Z",
                "groundStation": "Ohio 1",
                "tags": {"spacecraft": "HELIOS-1", "noradId": "99901"},
            }
        ],
    }
    dataset = convert("aws-ground-station", json.dumps(payload).encode(), now=NOW)
    assert dataset.contacts[0].planned_aos == datetime(2027, 1, 18, 0, 0, tzinfo=UTC)
    assert dataset.sources[0].time_scale == "gps"


def test_volume_above_the_information_rate_warns() -> None:
    payload = {
        "contactList": [
            {
                "contactId": "big",
                "contactStatus": "COMPLETED",
                "startTime": "2027-01-18T00:00:00Z",
                "endTime": "2027-01-18T00:01:00Z",
                "groundStation": "Ohio 1",
                "tags": {"spacecraft": "HELIOS-1", "noradId": "99901"},
                "downlinkSummary": {
                    "band": "S",
                    "downlinkRate": {"value": 1, "units": "Mbps"},
                    "bytesReceived": 10_000_000,
                },
            }
        ]
    }
    dataset = convert("aws-ground-station", json.dumps(payload).encode(), now=NOW)
    assert any(issue.code == "volume_exceeds_capacity" for issue in dataset.issues)


def test_setup_after_aos_is_rejected() -> None:
    from pydantic import ValidationError
    from tests.helpers import contact

    with pytest.raises(ValidationError):
        contact(setup_start=datetime(2027, 1, 18, 12, 1, tzinfo=UTC))
