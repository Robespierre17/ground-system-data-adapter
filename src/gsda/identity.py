"""Merge satellite and ground-station identities across provider exports.

Satellites join on NORAD catalog number when both sides have one, otherwise
on a normalized name (case and separators ignored). A name that points at two
different catalog numbers is not joined. Stations join only on canonical id,
which already includes the network, so two providers can both mean Svalbard
and still produce two station records.
"""

from __future__ import annotations

from collections import Counter
from typing import TypeVar

from gsda.codes import Code
from gsda.models import GroundStation, Issue, IssueSeverity, Satellite
from gsda.vocab import normalize_name

T = TypeVar("T")


def merge_satellites(
    satellites: list[Satellite],
) -> tuple[list[Satellite], dict[str, str], list[Issue]]:
    """Return merged satellites, a map from old id to canonical id, and warnings."""
    issues: list[Issue] = []
    if not satellites:
        return [], {}, issues

    parent: dict[str, str] = {}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parent[root_right] = root_left

    for satellite in satellites:
        parent.setdefault(satellite.id, satellite.id)

    norad_owner: dict[int, str] = {}
    for satellite in satellites:
        if satellite.norad_id is None:
            continue
        owner = norad_owner.get(satellite.norad_id)
        if owner is None:
            norad_owner[satellite.norad_id] = satellite.id
        else:
            union(owner, satellite.id)

    by_name: dict[str, list[Satellite]] = {}
    for satellite in satellites:
        by_name.setdefault(normalize_name(satellite.name), []).append(satellite)

    for group in by_name.values():
        norads = {satellite.norad_id for satellite in group if satellite.norad_id is not None}
        if len(norads) > 1:
            listed = ", ".join(str(item) for item in sorted(norads))
            issues.append(
                _warning(
                    Code.SATELLITE_NAME_COLLISION,
                    (
                        f"spacecraft name {group[0].name!r} is used by multiple NORAD ids "
                        f"({listed}); those records were not merged"
                    ),
                )
            )
            continue
        anchor = group[0].id
        for other in group[1:]:
            union(anchor, other.id)

    clusters: dict[str, list[Satellite]] = {}
    for satellite in satellites:
        clusters.setdefault(find(satellite.id), []).append(satellite)

    merged: list[Satellite] = []
    remap: dict[str, str] = {}
    for members in clusters.values():
        canonical, extra = _merge_satellite_fields(members)
        issues.extend(extra)
        merged.append(canonical)
        for member in members:
            remap[member.id] = canonical.id
    merged.sort(key=lambda item: item.id)
    return merged, remap, issues


def merge_stations(stations: list[GroundStation]) -> tuple[list[GroundStation], list[Issue]]:
    """Collapse station records that already share a canonical id."""
    groups: dict[str, list[GroundStation]] = {}
    for station in stations:
        groups.setdefault(station.id, []).append(station)
    merged: list[GroundStation] = []
    issues: list[Issue] = []
    for members in groups.values():
        station, extra = _merge_station_fields(members)
        merged.append(station)
        issues.extend(extra)
    merged.sort(key=lambda item: item.id)
    return merged, issues


def _merge_satellite_fields(members: list[Satellite]) -> tuple[Satellite, list[Issue]]:
    norads = {member.norad_id for member in members if member.norad_id is not None}
    if len(norads) > 1:
        raise RuntimeError("satellite cluster contains multiple NORAD ids")
    norad = next(iter(norads), None)
    chosen = _preferred_name(members)
    issues: list[Issue] = []
    if len({normalize_name(member.name) for member in members}) > 1:
        others = sorted({member.name for member in members if member.name != chosen})
        issues.append(
            _warning(
                Code.MERGE_SATELLITE_CONFLICT,
                (
                    f"NORAD {norad} was reported as {chosen!r} and also "
                    f"{', '.join(repr(item) for item in others)}; kept {chosen!r}"
                ),
                record_id=f"norad:{norad}" if norad is not None else None,
            )
        )
    canonical_id = f"norad:{norad}" if norad is not None else f"name:{normalize_name(chosen)}"
    cospar, cospar_issues = _unique(members, "cospar_id", "COSPAR id", canonical_id)
    operator, operator_issues = _unique(members, "operator", "operator", canonical_id)
    regime, regime_issues = _unique(members, "orbit_regime", "orbit regime", canonical_id)
    return (
        Satellite(
            id=canonical_id,
            name=chosen,
            norad_id=norad,
            cospar_id=cospar,
            operator=operator,
            orbit_regime=regime,
        ),
        [*issues, *cospar_issues, *operator_issues, *regime_issues],
    )


def _preferred_name(members: list[Satellite]) -> str:
    if len({normalize_name(member.name) for member in members}) > 1:
        return members[0].name
    counts = Counter(member.name for member in members)
    return counts.most_common(1)[0][0]


def _merge_station_fields(members: list[GroundStation]) -> tuple[GroundStation, list[Issue]]:
    first = members[0]
    if len(members) == 1:
        return first, []
    payload = first.model_dump()
    issues: list[Issue] = []
    fields = (
        "name",
        "network",
        "site_code",
        "antenna",
        "latitude_deg",
        "longitude_deg",
        "altitude_m",
        "region",
    )
    for other in members[1:]:
        for field in fields:
            new = getattr(other, field)
            current = payload[field]
            if new is None or current == new:
                continue
            if current is None:
                payload[field] = new
                continue
            issues.append(
                _warning(
                    Code.MERGE_STATION_CONFLICT,
                    (
                        f"station {first.id} field {field} disagrees "
                        f"({current!r} vs {new!r}); kept {current!r}"
                    ),
                    record_id=first.id,
                )
            )
    return GroundStation.model_validate(payload), issues


def _unique(
    members: list[Satellite],
    field: str,
    label: str,
    record_id: str,
) -> tuple[T | None, list[Issue]]:
    seen: list[T] = []
    for member in members:
        value: T | None = getattr(member, field)
        if value is None or value in seen:
            continue
        seen.append(value)
    if not seen:
        return None, []
    if len(seen) == 1:
        return seen[0], []
    rendered = ", ".join(repr(item) for item in seen)
    return seen[0], [
        _warning(
            Code.MERGE_SATELLITE_CONFLICT,
            f"{label} for {record_id} disagrees ({rendered}); kept {seen[0]!r}",
            record_id=record_id,
        )
    ]


def _warning(code: str, message: str, *, record_id: str | None = None) -> Issue:
    return Issue(
        severity=IssueSeverity.WARNING,
        code=code,
        message=message,
        provider="merge",
        record_id=record_id,
    )
