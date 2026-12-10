"""Fill two ground-station records that already share an id.

Adapters and merge both need this. They attach their own issue codes.
"""

from __future__ import annotations

from gsda.models import GroundStation

STATION_FIELDS = (
    "name",
    "network",
    "site_code",
    "antenna",
    "latitude_deg",
    "longitude_deg",
    "altitude_m",
    "region",
)


def fill_station(
    current: GroundStation, incoming: GroundStation
) -> tuple[GroundStation, list[tuple[str, object, object]]]:
    """Keep the current value when both sides disagree.

    Returns the merged station and ``(field, kept, discarded)`` conflicts.
    A null incoming value never overwrites a known one.
    """
    payload = current.model_dump()
    conflicts: list[tuple[str, object, object]] = []
    for field in STATION_FIELDS:
        new = getattr(incoming, field)
        old = payload[field]
        if new is None or new == old:
            continue
        if old is None:
            payload[field] = new
            continue
        conflicts.append((field, old, new))
    return GroundStation.model_validate(payload), conflicts
