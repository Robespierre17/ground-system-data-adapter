"""Headline numbers for a merged timeline.

These are the sentences an operator can read in the time it takes to walk up
to a booth screen: double bookings, maintenance collisions, lost downlink,
and antenna conflicts that are still open.
"""

from __future__ import annotations

from collections import Counter

from gsda.models import (
    CanonicalDataset,
    Contact,
    ContactStatus,
    OverlapDisposition,
    OverlapKind,
)
from gsda.sites import resolve_site

_NOT_A_BOOKING = frozenset({ContactStatus.CANCELLED, ContactStatus.FAILED_TO_SCHEDULE})
_LOST = frozenset({ContactStatus.FAILED, ContactStatus.PARTIAL})


def summarize(dataset: CanonicalDataset) -> list[str]:
    """Return the short lines printed by ``gsda merge`` and the timeline page."""
    lines: list[str] = []
    bookings = Counter(_double_booked_sites(dataset))
    for site, count in bookings.most_common():
        if count == 1:
            lines.append(f"same {site} pass booked on two networks (paid twice)")
        else:
            lines.append(f"{count} {site} passes booked on two networks (paid twice)")
    collisions = _maintenance_collisions(dataset)
    if collisions == 1:
        lines.append("1 committed pass collides with maintenance")
    else:
        lines.append(f"{collisions} committed passes collide with maintenance")
    lost_gb = _lost_bytes(dataset) / 1_000_000_000
    lines.append(f"{lost_gb:.2f} GB of downlink lost to failed or partial passes")
    minutes = _conflict_minutes(dataset)
    unit = "minute" if round(minutes) == 1 else "minutes"
    lines.append(f"{minutes:.0f} {unit} of station conflict")
    return lines


def _double_booked_sites(dataset: CanonicalDataset) -> list[str]:
    stations = {station.id: station for station in dataset.ground_stations}
    grouped: dict[str, list[Contact]] = {}
    for contact in dataset.contacts:
        if contact.pass_group_id:
            grouped.setdefault(contact.pass_group_id, []).append(contact)
    sites: list[str] = []
    for members in grouped.values():
        booked = [item for item in members if item.status not in _NOT_A_BOOKING]
        if len({item.provider for item in booked}) < 2:
            continue
        station = stations.get(booked[0].ground_station_id)
        site = resolve_site(station) if station is not None else None
        sites.append(site.name if site is not None else booked[0].ground_station_id)
    return sites


def _maintenance_collisions(dataset: CanonicalDataset) -> int:
    by_id = {contact.id: contact for contact in dataset.contacts}
    hits: set[str] = set()
    for overlap in dataset.overlaps:
        if overlap.kind is not OverlapKind.OUTAGE_COLLISION or not overlap.contact_ids:
            continue
        contact = by_id.get(overlap.contact_ids[0])
        if contact is not None and contact.commitment.value == "committed":
            hits.add(contact.id)
    return len(hits)


def _lost_bytes(dataset: CanonicalDataset) -> float:
    lost = 0.0
    for contact in dataset.contacts:
        if contact.status not in _LOST or contact.downlink_rate_bps is None:
            continue
        duration = (contact.planned_los - contact.planned_aos).total_seconds()
        capacity = contact.downlink_rate_bps * duration / 8.0
        received = float(contact.data_volume_bytes or 0)
        lost += max(0.0, capacity - received)
    return lost


def _conflict_minutes(dataset: CanonicalDataset) -> float:
    seconds = sum(
        overlap.overlap_seconds
        for overlap in dataset.overlaps
        if overlap.kind is OverlapKind.STATION_CONFLICT
        and overlap.disposition is OverlapDisposition.CONFLICT
    )
    return seconds / 60.0
