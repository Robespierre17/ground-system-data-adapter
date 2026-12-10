"""Detect same-spacecraft overlaps and likely duplicate reports of one pass."""

from __future__ import annotations

from datetime import datetime, timedelta

from gsda.codes import Code
from gsda.models import Contact, ContactStatus, Issue, IssueSeverity, Overlap, OverlapKind

_ACTIVE = frozenset(
    {
        ContactStatus.SCHEDULED,
        ContactStatus.IN_PROGRESS,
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


def detect_overlaps(
    contacts: list[Contact],
    *,
    duplicate_tolerance: timedelta = timedelta(seconds=60),
    issue_provider: str = "merge",
) -> tuple[list[Overlap], list[Issue]]:
    """Pair contacts that share a spacecraft.

    A possible duplicate is a pair whose planned windows both start and end
    within ``duplicate_tolerance``, whatever their status. Any other positive
    overlap is ``same_spacecraft`` only when both contacts are active
    (a cancelled or rejected window does not consume the aperture).
    """
    if duplicate_tolerance < timedelta(0):
        raise ValueError("duplicate_tolerance must be >= 0")
    grouped: dict[str, list[Contact]] = {}
    for contact in contacts:
        grouped.setdefault(contact.satellite_id, []).append(contact)

    overlaps: list[Overlap] = []
    issues: list[Issue] = []
    for satellite_id, group in grouped.items():
        ordered = sorted(group, key=lambda item: item.id)
        for index, left in enumerate(ordered):
            for right in ordered[index + 1 :]:
                found = _pair(
                    left,
                    right,
                    satellite_id=satellite_id,
                    duplicate_tolerance=duplicate_tolerance,
                    issue_provider=issue_provider,
                )
                if found is None:
                    continue
                record, issue = found
                overlaps.append(record)
                if issue is not None:
                    issues.append(issue)
    overlaps.sort(key=lambda item: (item.start, item.id))
    return overlaps, issues


def _pair(
    left: Contact,
    right: Contact,
    *,
    satellite_id: str,
    duplicate_tolerance: timedelta,
    issue_provider: str,
) -> tuple[Overlap, Issue | None] | None:
    contact_ids = sorted((left.id, right.id))
    duplicate = _endpoints_match(left, right, duplicate_tolerance)
    interval = _intersection(left, right)
    if duplicate:
        if interval is not None:
            start, end = interval
            seconds = (end - start).total_seconds()
        else:
            start = max(left.planned_aos, right.planned_aos)
            end = start
            seconds = 0.0
        record = _overlap(
            kind=OverlapKind.POSSIBLE_DUPLICATE,
            satellite_id=satellite_id,
            contact_ids=contact_ids,
            start=start,
            end=end,
            overlap_seconds=seconds,
        )
        issue = _status_issue(left, right, issue_provider) if _disagrees(left, right) else None
        return record, issue
    if interval is not None and left.status in _ACTIVE and right.status in _ACTIVE:
        start, end = interval
        return (
            _overlap(
                kind=OverlapKind.SAME_SPACECRAFT,
                satellite_id=satellite_id,
                contact_ids=contact_ids,
                start=start,
                end=end,
                overlap_seconds=(end - start).total_seconds(),
            ),
            None,
        )
    return None


def _overlap(
    *,
    kind: OverlapKind,
    satellite_id: str,
    contact_ids: list[str],
    start: datetime,
    end: datetime,
    overlap_seconds: float,
) -> Overlap:
    return Overlap(
        id=f"ov:{kind.value}:{contact_ids[0]}:{contact_ids[1]}",
        kind=kind,
        satellite_id=satellite_id,
        contact_ids=contact_ids,
        start=start,
        end=end,
        overlap_seconds=overlap_seconds,
    )


def _endpoints_match(left: Contact, right: Contact, tolerance: timedelta) -> bool:
    return (
        abs(left.planned_aos - right.planned_aos) <= tolerance
        and abs(left.planned_los - right.planned_los) <= tolerance
    )


def _intersection(left: Contact, right: Contact) -> tuple[datetime, datetime] | None:
    start = max(left.planned_aos, right.planned_aos)
    end = min(left.planned_los, right.planned_los)
    if end > start:
        return start, end
    return None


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
        record_id=left.id if left.id < right.id else right.id,
        message=(
            f"{left.id} is {left.status.value} ({left_raw}) and {right.id} is "
            f"{right.status.value} ({right_raw}); the planned windows match, "
            "so this is one pass with two outcomes rather than two passes"
        ),
    )
