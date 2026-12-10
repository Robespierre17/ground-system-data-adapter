"""Accumulate canonical records while an adapter parses one file."""

from __future__ import annotations

from datetime import datetime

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
    StationOutage,
)
from gsda.overlap import assign_pass_groups, detect_overlaps
from gsda.sites import resolve_site
from gsda.stationmerge import fill_station
from gsda.timeutil import TimeError, apply_time_scale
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
        duplicate_ratio: float = 0.8,
        time_scale: str | None = None,
    ) -> None:
        self.provider = provider
        self.source_name = source_name
        self.media_type = media_type
        self.now = now
        self.note = note
        self.duplicate_ratio = duplicate_ratio
        self.time_scale = time_scale
        self.issues: list[Issue] = []
        self._satellites: dict[str, Satellite] = {}
        self._stations: dict[str, GroundStation] = {}
        self._contacts: list[Contact] = []
        self._events: list[LinkEvent] = []
        self._outages: list[StationOutage] = []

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

    def add_outage(self, outage: StationOutage) -> None:
        self._outages.append(outage)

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
        if self.time_scale:
            try:
                apply_time_scale(self.now, self.time_scale)
            except TimeError as exc:
                self.error(exc.code, str(exc))
                self.time_scale = None
        contacts = sorted(self._shift_contacts(), key=lambda item: (item.planned_aos, item.id))
        outages = self._shift_outages()
        events = [self._shift_event(event) for event in self._events]
        self._audit(contacts)
        stations = sorted(self._stations.values(), key=lambda item: item.id)
        overlaps, extra = detect_overlaps(
            contacts,
            stations,
            outages,
            duplicate_ratio=self.duplicate_ratio,
            issue_provider=self.provider,
        )
        self.issues.extend(extra)
        contacts = assign_pass_groups(contacts, overlaps)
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
                    time_scale=self.time_scale,
                )
            ],
            satellites=sorted(self._satellites.values(), key=lambda item: item.id),
            ground_stations=stations,
            contacts=contacts,
            link_events=sorted(events, key=lambda item: (item.timestamp, item.id)),
            station_outages=sorted(outages, key=lambda item: (item.start, item.id)),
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
        merged, conflicts = fill_station(current, incoming)
        for field, old, new in conflicts:
            self.warning(
                Code.STATION_FIELD_CONFLICT,
                f"station {current.id} field {field} disagrees ({old!r} vs {new!r}); kept {old!r}",
                record_id=current.id,
            )
        return merged

    def _audit(self, contacts: list[Contact]) -> None:
        for contact in contacts:
            self._audit_volume(contact)
            self._audit_elevation(contact)

    def _audit_volume(self, contact: Contact) -> None:
        if contact.data_volume_bytes is None or contact.downlink_rate_bps is None:
            return
        duration = (contact.planned_los - contact.planned_aos).total_seconds()
        capacity = contact.downlink_rate_bps * duration / 8.0
        if contact.data_volume_bytes > capacity:
            self.warning(
                Code.VOLUME_EXCEEDS_CAPACITY,
                (
                    f"{contact.id} reports {contact.data_volume_bytes} bytes, above the "
                    f"{capacity:.0f} bytes its information rate can carry in the planned window"
                ),
                record_id=contact.id,
            )

    def _audit_elevation(self, contact: Contact) -> None:
        elevation = contact.max_elevation_deg
        if elevation is None:
            return
        station = self._stations.get(contact.ground_station_id)
        site = resolve_site(station) if station is not None else None
        mask = site.min_elevation_deg if site is not None else None
        if elevation <= 0 or (mask is not None and elevation < mask):
            limit = "0" if elevation <= 0 else f"the {mask:g} deg site mask"
            self.warning(
                Code.ELEVATION_BELOW_MASK,
                f"{contact.id} max elevation {elevation:g} deg is at or below {limit}",
                record_id=contact.id,
            )

    def _shift_contacts(self) -> list[Contact]:
        shifted: list[Contact] = []
        for contact in self._contacts:
            fields = {
                name: self._shift_time(getattr(contact, name))
                for name in (
                    "planned_aos",
                    "planned_los",
                    "actual_aos",
                    "actual_los",
                    "visibility_start",
                    "visibility_end",
                    "setup_start",
                    "teardown_end",
                )
            }
            shifted.append(contact.model_copy(update=fields))
        return shifted

    def _shift_outages(self) -> list[StationOutage]:
        return [
            outage.model_copy(
                update={
                    "start": self._shift_required(outage.start),
                    "end": self._shift_required(outage.end),
                }
            )
            for outage in self._outages
        ]

    def _shift_event(self, event: LinkEvent) -> LinkEvent:
        return event.model_copy(update={"timestamp": self._shift_required(event.timestamp)})

    def _shift_time(self, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return apply_time_scale(value, self.time_scale)

    def _shift_required(self, value: datetime) -> datetime:
        return apply_time_scale(value, self.time_scale)


def pydantic_message(exc: ValidationError) -> str:
    """Flatten a pydantic error into one line an adapter can attach to a record."""
    parts: list[str] = []
    for error in exc.errors():
        location = ".".join(str(item) for item in error["loc"])
        parts.append(f"{location}: {error['msg']}" if location else str(error["msg"]))
    return "; ".join(parts) if parts else str(exc)
