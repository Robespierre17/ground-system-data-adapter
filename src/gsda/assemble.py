"""Accumulate canonical records while an adapter parses one file."""

from __future__ import annotations

from datetime import datetime, timedelta

from pydantic import ValidationError

from gsda.codes import Code
from gsda.models import (
    SCHEMA_VERSION,
    CanonicalDataset,
    Contact,
    GroundStation,
    Issue,
    IssueSeverity,
    LinkEvent,
    Satellite,
    SourceDescriptor,
)
from gsda.overlap import detect_overlaps
from gsda.vocab import normalize_name


class Builder:
    """Collect entities for one provider file.

    Callers parse into local variables and record issues first, then add
    entities only for records that produced no error-severity issues. That
    keeps a bad row from leaving an orphan satellite behind.
    """

    def __init__(
        self,
        *,
        provider: str,
        source_name: str | None,
        media_type: str,
        now: datetime,
        note: str,
        duplicate_tolerance: timedelta = timedelta(seconds=60),
    ) -> None:
        self.provider = provider
        self.source_name = source_name
        self.media_type = media_type
        self.now = now
        self.note = note
        self.duplicate_tolerance = duplicate_tolerance
        self.issues: list[Issue] = []
        self._satellites: dict[str, Satellite] = {}
        self._stations: dict[str, GroundStation] = {}
        self._contacts: list[Contact] = []
        self._events: list[LinkEvent] = []

    def error(
        self,
        code: str,
        message: str,
        *,
        path: str | None = None,
        record_id: str | None = None,
    ) -> None:
        self._add(IssueSeverity.ERROR, code, message, path=path, record_id=record_id)

    def warning(
        self,
        code: str,
        message: str,
        *,
        path: str | None = None,
        record_id: str | None = None,
    ) -> None:
        self._add(IssueSeverity.WARNING, code, message, path=path, record_id=record_id)

    def mark(self) -> int:
        """Return a cursor so a caller can see which issues a record added."""
        return len(self.issues)

    def has_error_since(self, mark: int) -> bool:
        return any(item.severity is IssueSeverity.ERROR for item in self.issues[mark:])

    def add_satellite(self, satellite: Satellite) -> str:
        """Insert or fill a satellite. Returns the id to store on contacts."""
        existing = self._satellites.get(satellite.id)
        if existing is None:
            self._satellites[satellite.id] = satellite
            return satellite.id
        self._satellites[satellite.id] = self._fill_satellite(existing, satellite)
        return satellite.id

    def add_station(self, station: GroundStation) -> str:
        existing = self._stations.get(station.id)
        if existing is None:
            self._stations[station.id] = station
            return station.id
        self._stations[station.id] = self._fill_station(existing, station)
        return station.id

    def add_contact(self, contact: Contact) -> None:
        if any(current.id == contact.id for current in self._contacts):
            self.error(
                Code.DUPLICATE_CONTACT_ID,
                f"duplicate contact id {contact.id}",
                record_id=contact.provider_contact_id,
            )
            return
        self._contacts.append(contact)

    def add_link(self, event: LinkEvent) -> None:
        known = {contact.id for contact in self._contacts}
        if event.contact_id not in known:
            self.error(
                Code.ORPHAN_LINK_EVENT,
                f"link sample {event.id} references unknown contact {event.contact_id}",
                record_id=event.contact_id,
            )
            return
        self._events.append(event)

    def finish(self) -> CanonicalDataset:
        if not self._contacts and not any(
            item.severity is IssueSeverity.ERROR for item in self.issues
        ):
            self.warning(Code.EMPTY_SCHEDULE, "no contacts were found in this file")
        contacts = sorted(self._contacts, key=lambda item: (item.planned_aos, item.id))
        overlaps, extra = detect_overlaps(
            contacts,
            duplicate_tolerance=self.duplicate_tolerance,
            issue_provider=self.provider,
        )
        self.issues.extend(extra)
        return CanonicalDataset(
            schema_version=SCHEMA_VERSION,
            kind="provider_export",
            generated_at=self.now,
            sources=[
                SourceDescriptor(
                    provider=self.provider,
                    source_name=self.source_name,
                    media_type=self.media_type,
                    exported_at=self.now,
                    note=self.note,
                )
            ],
            satellites=sorted(self._satellites.values(), key=lambda item: item.id),
            ground_stations=sorted(self._stations.values(), key=lambda item: item.id),
            contacts=contacts,
            link_events=sorted(self._events, key=lambda item: (item.timestamp, item.id)),
            overlaps=overlaps,
            issues=self.issues,
        )

    def _add(
        self,
        severity: IssueSeverity,
        code: str,
        message: str,
        *,
        path: str | None,
        record_id: str | None,
    ) -> None:
        self.issues.append(
            Issue(
                severity=severity,
                code=code,
                message=message,
                path=path,
                provider=self.provider,
                record_id=record_id,
            )
        )

    def _fill_satellite(self, current: Satellite, incoming: Satellite) -> Satellite:
        payload = current.model_dump()
        for field in ("name", "norad_id", "cospar_id", "operator", "orbit_regime"):
            new = getattr(incoming, field)
            old = payload[field]
            if new is None or new == old:
                continue
            if old is None:
                payload[field] = new
                continue
            if field == "name" and normalize_name(str(old)) == normalize_name(str(new)):
                continue
            self.warning(
                Code.SATELLITE_FIELD_CONFLICT,
                (
                    f"satellite {current.id} field {field} disagrees "
                    f"({old!r} vs {new!r}); kept {old!r}"
                ),
                record_id=current.id,
            )
        return Satellite.model_validate(payload)

    def _fill_station(self, current: GroundStation, incoming: GroundStation) -> GroundStation:
        payload = current.model_dump()
        for field in (
            "name",
            "network",
            "site_code",
            "antenna",
            "latitude_deg",
            "longitude_deg",
            "altitude_m",
            "region",
        ):
            new = getattr(incoming, field)
            old = payload[field]
            if new is None or new == old:
                continue
            if old is None:
                payload[field] = new
                continue
            self.warning(
                Code.STATION_FIELD_CONFLICT,
                f"station {current.id} field {field} disagrees ({old!r} vs {new!r}); kept {old!r}",
                record_id=current.id,
            )
        return GroundStation.model_validate(payload)


def pydantic_message(exc: ValidationError) -> str:
    """Flatten a pydantic error into one line an adapter can attach to a record."""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error["loc"])
        parts.append(f"{location}: {error['msg']}" if location else str(error["msg"]))
    return "; ".join(parts) if parts else str(exc)
