"""Public operations: convert one file, merge several datasets, load JSON."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

from pydantic import ValidationError

from gsda.adapters.registry import get_adapter, list_providers
from gsda.assemble import pydantic_message
from gsda.codes import STRUCTURAL_CODES, Code
from gsda.errors import ConversionError, GsdaError, SchemaVersionError
from gsda.identity import merge_satellites, merge_stations
from gsda.models import (
    SCHEMA_VERSION,
    CanonicalDataset,
    Issue,
    IssueSeverity,
    dump_dataset,
    export_json_schema,
)
from gsda.overlap import assign_pass_groups, detect_overlaps

SourceInput = str | Path | bytes | bytearray | BinaryIO

__all__ = [
    "convert",
    "dump_dataset",
    "export_json_schema",
    "get_adapter",
    "list_providers",
    "load_dataset",
    "merge",
]


def convert(
    provider: str,
    source: SourceInput,
    *,
    lenient: bool = False,
    now: datetime | None = None,
    duplicate_ratio: float = 0.8,
    source_name: str | None = None,
) -> CanonicalDataset:
    """Convert one provider file into a canonical dataset.

    Strict mode (the default) raises :class:`ConversionError` when any record
    has an error-severity issue, after collecting every issue it can.
    ``lenient=True`` returns the records that parsed and keeps the errors on
    ``dataset.issues``. Unreadable input and a missing CSV header still raise.
    """
    if not 0 < duplicate_ratio <= 1:
        raise ValueError("duplicate_ratio must be in (0, 1]")
    adapter = get_adapter(provider)
    data, inferred = _read(source)
    moment = _clock(now)
    dataset = adapter.build(
        data,
        source_name=source_name if source_name is not None else inferred,
        now=moment,
        duplicate_ratio=duplicate_ratio,
    )
    _raise_if_blocking(dataset, lenient=lenient)
    return dataset


def merge(
    datasets: list[CanonicalDataset],
    *,
    now: datetime | None = None,
    duplicate_ratio: float = 0.8,
) -> CanonicalDataset:
    """Combine provider exports into one timeline.

    Satellites with the same NORAD id (or, failing that, the same normalized
    name) become one record. Stations are never joined across networks.
    Overlaps are recomputed. Passes whose ids collide raise
    :class:`ConversionError` instead of silently dropping a contact.
    """
    if not 0 < duplicate_ratio <= 1:
        raise ValueError("duplicate_ratio must be in (0, 1]")
    if not datasets:
        raise ConversionError(
            [
                Issue(
                    severity=IssueSeverity.ERROR,
                    code=Code.EMPTY_INPUT,
                    message="merge needs at least one dataset",
                    provider="merge",
                )
            ]
        )
    for dataset in datasets:
        if dataset.schema_version != SCHEMA_VERSION:
            raise SchemaVersionError(dataset.schema_version)

    satellites, remap, satellite_issues = merge_satellites(
        [satellite for dataset in datasets for satellite in dataset.satellites]
    )
    stations, station_issues = merge_stations(
        [station for dataset in datasets for station in dataset.ground_stations]
    )
    contacts = []
    seen: set[str] = set()
    duplicates: list[Issue] = []
    for dataset in datasets:
        for contact in dataset.contacts:
            mapped = remap.get(contact.satellite_id)
            if mapped is None:
                duplicates.append(
                    Issue(
                        severity=IssueSeverity.ERROR,
                        code=Code.INVALID_RECORD,
                        message=(
                            f"contact {contact.id} references satellite "
                            f"{contact.satellite_id}, which is not in the dataset"
                        ),
                        provider="merge",
                        record_id=contact.id,
                    )
                )
                continue
            updated = contact.model_copy(update={"satellite_id": mapped})
            if updated.id in seen:
                duplicates.append(
                    Issue(
                        severity=IssueSeverity.ERROR,
                        code=Code.DUPLICATE_CONTACT_ID,
                        message=f"contact {updated.id} appears in more than one input",
                        provider="merge",
                        record_id=updated.id,
                    )
                )
            seen.add(updated.id)
            contacts.append(updated)
    carried = [
        issue
        for dataset in datasets
        for issue in dataset.issues
        if issue.code not in Code.MERGE_DERIVED
    ]
    if duplicates:
        raise ConversionError([*carried, *satellite_issues, *station_issues, *duplicates])

    contacts.sort(key=lambda item: (item.planned_aos, item.id))
    outages = [outage for dataset in datasets for outage in dataset.station_outages]
    overlaps, overlap_issues = detect_overlaps(
        contacts,
        stations,
        outages,
        duplicate_ratio=duplicate_ratio,
        issue_provider="merge",
    )
    contacts = assign_pass_groups(contacts, overlaps)
    events = [event for dataset in datasets for event in dataset.link_events]
    events.sort(key=lambda item: (item.timestamp, item.id))
    return CanonicalDataset(
        schema_version=SCHEMA_VERSION,
        kind="merged_timeline",
        generated_at=_clock(now),
        sources=[source for dataset in datasets for source in dataset.sources],
        satellites=satellites,
        ground_stations=stations,
        contacts=contacts,
        link_events=events,
        station_outages=sorted(outages, key=lambda item: (item.start, item.id)),
        overlaps=overlaps,
        issues=[*carried, *satellite_issues, *station_issues, *overlap_issues],
    )


def load_dataset(source: SourceInput) -> CanonicalDataset:
    """Read a canonical JSON file produced by ``convert`` or ``merge``."""
    data, name = _read(source)
    try:
        payload = json.loads(data)
    except json.JSONDecodeError as exc:
        label = name or "input"
        raise GsdaError(f"{label}: invalid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise SchemaVersionError(None)
    version = payload.get("schema_version")
    if version != SCHEMA_VERSION:
        raise SchemaVersionError(version)
    try:
        return CanonicalDataset.model_validate(payload)
    except ValidationError as exc:
        raise GsdaError(pydantic_message(exc)) from exc


def _raise_if_blocking(dataset: CanonicalDataset, *, lenient: bool) -> None:
    errors = [issue for issue in dataset.issues if issue.severity is IssueSeverity.ERROR]
    structural = [issue for issue in errors if issue.code in STRUCTURAL_CODES]
    if structural or (errors and not lenient):
        raise ConversionError(dataset.issues)


def _clock(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now(UTC)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    return now.astimezone(UTC)


def _read(source: SourceInput) -> tuple[bytes, str | None]:
    if isinstance(source, (bytes, bytearray)):
        return bytes(source), None
    if isinstance(source, (str, Path)):
        path = Path(source)
        return path.read_bytes(), path.name
    data = source.read()
    encoded = data.encode("utf-8") if isinstance(data, str) else data
    name = getattr(source, "name", None)
    if isinstance(name, str) and name:
        return encoded, Path(name).name
    return encoded, None
