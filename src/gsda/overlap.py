"""Find duplicate reports, band conflicts, antenna clashes, and outage collisions.

Pair generation is a sweep: intervals are sorted by start time and compared
only with intervals that are still open. That stays linear in the number of
overlaps instead of quadratic in the number of contacts.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from gsda.codes import Code
from gsda.models import (
    Contact,
    ContactStatus,
    GroundStation,
    Issue,
    IssueSeverity,
    Overlap,
    OverlapDisposition,
    OverlapKind,
    StationOutage,
)
from gsda.sites import same_physical_site

_ACTIVE = frozenset(
    {
        ContactStatus.SCHEDULED,
        ContactStatus.IN_PROGRESS,
        ContactStatus.COMPLETED,
        ContactStatus.PARTIAL,
        ContactStatus.FAILED,
    }
)
_HISTORICAL = frozenset(
    {
        ContactStatus.COMPLETED,
        ContactStatus.PARTIAL,
        ContactStatus.FAILED,
    }
)
_BAD = frozenset(
    {
        ContactStatus.FAILED,
        ContactStatus.FAILED_TO_SCHEDULE,
        ContactStatus.CANCELLED,
    }
)
_OPEN = frozenset(
    {
        ContactStatus.SCHEDULED,
        ContactStatus.IN_PROGRESS,
        ContactStatus.COMPLETED,
        ContactStatus.PARTIAL,
    }
)

_DEFAULT_RATIO = 0.8


def detect_overlaps(
    contacts: list[Contact],
    stations: list[GroundStation] | None = None,
    outages: list[StationOutage] | None = None,
    *,
    duplicate_ratio: float = _DEFAULT_RATIO,
    issue_provider: str = "merge",
) -> tuple[list[Overlap], list[Issue]]:
    """Return overlaps and the warnings that go with duplicate disagreements.

    A possible duplicate requires a different provider, the same physical site,
    and a shared interval of at least ``duplicate_ratio`` of the shorter window.
    CCSDS beginning-of-track, a mask AOS, and an AWS reservation of one pass
    are not the same endpoints; the ratio is what makes a 30-90 s offset match.
    """
    if not 0 < duplicate_ratio <= 1:
        raise ValueError("duplicate_ratio must be in (0, 1]")
    by_station = {station.id: station for station in stations or []}
    overlaps: list[Overlap] = []
    issues: list[Issue] = []

    by_satellite: dict[str, list[Contact]] = {}
    for contact in contacts:
        by_satellite.setdefault(contact.satellite_id, []).append(contact)
    for satellite_id, group in by_satellite.items():
        for left, right in _sweep(group, _planned):
            found = _satellite_pair(
                left,
                right,
                satellite_id=satellite_id,
                stations=by_station,
                duplicate_ratio=duplicate_ratio,
                issue_provider=issue_provider,
            )
            if found is None:
                continue
            record, issue = found
            overlaps.append(record)
            if issue is not None:
                issues.append(issue)

    by_aperture: dict[str, list[Contact]] = {}
    for contact in contacts:
        if contact.status in _ACTIVE:
            by_aperture.setdefault(contact.ground_station_id, []).append(contact)
    for aperture_id, group in by_aperture.items():
        for left, right in _sweep(group, _busy):
            if left.satellite_id == right.satellite_id:
                continue
            interval = _intersection(*_busy(left), *_busy(right))
            if interval is None:
                continue
            start, end = interval
            overlaps.append(
                _make(
                    kind=OverlapKind.STATION_CONFLICT,
                    disposition=_disposition(left, right, conflict=True),
                    contact_ids=sorted((left.id, right.id)),
                    satellite_id=min(left.satellite_id, right.satellite_id),
                    ground_station_id=aperture_id,
                    start=start,
                    end=end,
                )
            )

    for outage in outages or []:
        for contact in contacts:
            if contact.ground_station_id != outage.ground_station_id:
                continue
            if contact.status in {ContactStatus.CANCELLED, ContactStatus.FAILED_TO_SCHEDULE}:
                continue
            interval = _intersection(*_busy(contact), outage.start, outage.end)
            if interval is None:
                continue
            start, end = interval
            historical = contact.status in _HISTORICAL
            overlaps.append(
                _make(
                    kind=OverlapKind.OUTAGE_COLLISION,
                    disposition=(
                        OverlapDisposition.HISTORICAL if historical else OverlapDisposition.CONFLICT
                    ),
                    contact_ids=[contact.id],
                    satellite_id=contact.satellite_id,
                    ground_station_id=outage.ground_station_id,
                    outage_id=outage.id,
                    start=start,
                    end=end,
                )
            )

    overlaps.sort(key=lambda item: (item.start, item.id))
    return overlaps, issues


def assign_pass_groups(contacts: list[Contact], overlaps: list[Overlap]) -> list[Contact]:
    """Give every contact a pass_group_id. Duplicate reports share one id."""
    parent = {contact.id: contact.id for contact in contacts}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for overlap in overlaps:
        if overlap.kind is not OverlapKind.POSSIBLE_DUPLICATE or len(overlap.contact_ids) != 2:
            continue
        if overlap.contact_ids[0] in parent and overlap.contact_ids[1] in parent:
            union(overlap.contact_ids[0], overlap.contact_ids[1])

    members: dict[str, list[str]] = {}
    for contact_id in parent:
        members.setdefault(find(contact_id), []).append(contact_id)
    labels = {
        contact_id: f"pass:{min(group)}" for group in members.values() for contact_id in group
    }
    return [
        contact.model_copy(update={"pass_group_id": labels[contact.id]}) for contact in contacts
    ]


def _satellite_pair(
    left: Contact,
    right: Contact,
    *,
    satellite_id: str,
    stations: dict[str, GroundStation],
    duplicate_ratio: float,
    issue_provider: str,
) -> tuple[Overlap, Issue | None] | None:
    interval = _intersection(*_planned(left), *_planned(right))
    if interval is None:
        return None
    start, end = interval
    seconds = (end - start).total_seconds()
    contact_ids = sorted((left.id, right.id))
    if _is_duplicate(left, right, stations, duplicate_ratio, seconds):
        record = _make(
            kind=OverlapKind.POSSIBLE_DUPLICATE,
            disposition=_disposition(left, right, conflict=False),
            contact_ids=contact_ids,
            satellite_id=satellite_id,
            start=start,
            end=end,
        )
        issue = _status_issue(left, right, issue_provider) if _disagrees(left, right) else None
        return record, issue
    if left.status not in _ACTIVE or right.status not in _ACTIVE:
        return None
    same_band = left.band is not None and left.band == right.band
    return (
        _make(
            kind=OverlapKind.SAME_SPACECRAFT,
            disposition=_disposition(left, right, conflict=same_band),
            contact_ids=contact_ids,
            satellite_id=satellite_id,
            start=start,
            end=end,
        ),
        None,
    )


def _is_duplicate(
    left: Contact,
    right: Contact,
    stations: dict[str, GroundStation],
    duplicate_ratio: float,
    shared_seconds: float,
) -> bool:
    if left.provider == right.provider:
        return False
    shorter = min(_duration(left), _duration(right))
    if shorter <= 0 or shared_seconds / shorter < duplicate_ratio:
        return False
    left_station = stations.get(left.ground_station_id)
    right_station = stations.get(right.ground_station_id)
    if left_station is None or right_station is None:
        return False
    return same_physical_site(left_station, right_station)


def _disposition(left: Contact, right: Contact, *, conflict: bool) -> OverlapDisposition:
    if left.status in _HISTORICAL and right.status in _HISTORICAL:
        return OverlapDisposition.HISTORICAL
    if conflict:
        return OverlapDisposition.CONFLICT
    return OverlapDisposition.INFORMATIONAL


def _disagrees(left: Contact, right: Contact) -> bool:
    statuses = {left.status, right.status}
    return bool(statuses & _BAD) and bool(statuses & _OPEN)


def _status_issue(left: Contact, right: Contact, provider: str) -> Issue:
    left_raw = left.raw_status or left.status.value
    right_raw = right.raw_status or right.status.value
    return Issue(
        severity=IssueSeverity.WARNING,
        code=Code.DUPLICATE_STATUS_DISAGREEMENT,
        provider=provider,
        record_id=min(left.id, right.id),
        message=(
            f"{left.id} is {left.status.value} ({left_raw}) and {right.id} is "
            f"{right.status.value} ({right_raw}); the windows are one pass with two outcomes"
        ),
    )


def _make(
    *,
    kind: OverlapKind,
    disposition: OverlapDisposition,
    contact_ids: list[str],
    start: datetime,
    end: datetime,
    satellite_id: str | None = None,
    ground_station_id: str | None = None,
    outage_id: str | None = None,
) -> Overlap:
    suffix = ":".join(contact_ids)
    if outage_id:
        suffix = f"{suffix}:{outage_id}"
    return Overlap(
        id=f"ov:{kind.value}:{suffix}",
        kind=kind,
        disposition=disposition,
        satellite_id=satellite_id,
        ground_station_id=ground_station_id,
        outage_id=outage_id,
        contact_ids=contact_ids,
        start=start,
        end=end,
        overlap_seconds=(end - start).total_seconds(),
    )


def _sweep(
    items: list[Contact],
    window: Callable[[Contact], tuple[datetime, datetime]],
) -> list[tuple[Contact, Contact]]:
    ordered = sorted(items, key=lambda item: (window(item)[0], item.id))
    active: list[Contact] = []
    pairs: list[tuple[Contact, Contact]] = []
    for item in ordered:
        start, _end = window(item)
        active = [other for other in active if window(other)[1] > start]
        for other in active:
            pairs.append((other, item))
        active.append(item)
    return pairs


def _planned(contact: Contact) -> tuple[datetime, datetime]:
    return contact.planned_aos, contact.planned_los


def _busy(contact: Contact) -> tuple[datetime, datetime]:
    return contact.setup_start or contact.planned_aos, contact.teardown_end or contact.planned_los


def _duration(contact: Contact) -> float:
    return (contact.planned_los - contact.planned_aos).total_seconds()


def _intersection(
    start_a: datetime,
    end_a: datetime,
    start_b: datetime,
    end_b: datetime,
) -> tuple[datetime, datetime] | None:
    start = max(start_a, start_b)
    end = min(end_a, end_b)
    if end > start:
        return start, end
    return None
