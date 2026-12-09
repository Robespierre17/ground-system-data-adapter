"""Builders for canonical records in unit tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from gsda import (
    SCHEMA_VERSION,
    CanonicalDataset,
    Commitment,
    Contact,
    ContactStatus,
    GroundStation,
    Satellite,
    WindowKind,
)

T0 = datetime(2027, 1, 18, 12, 0, tzinfo=UTC)


def satellite(
    norad: int = 99901,
    name: str = "HELIOS-1",
    **overrides: object,
) -> Satellite:
    payload: dict[str, object] = {
        "id": f"norad:{norad}",
        "name": name,
        "norad_id": norad,
        "operator": "Helios Imaging",
        "orbit_regime": "sso",
    }
    payload.update(overrides)
    return Satellite.model_validate(payload)


def station(
    network: str = "aws-ground-station", code: str = "ohio-1", **overrides: object
) -> GroundStation:
    payload: dict[str, object] = {
        "id": f"gs:{network}:{code}",
        "name": code,
        "network": network,
        "site_code": code,
    }
    payload.update(overrides)
    return GroundStation.model_validate(payload)


def contact(
    *,
    contact_id: str = "aws-ground-station:c1",
    provider: str = "aws-ground-station",
    native_id: str = "c1",
    satellite_id: str = "norad:99901",
    station_id: str = "gs:aws-ground-station:ohio-1",
    status: ContactStatus = ContactStatus.SCHEDULED,
    start: datetime | None = None,
    minutes: int = 10,
    **overrides: object,
) -> Contact:
    aos = start or T0
    payload: dict[str, object] = {
        "id": contact_id,
        "provider": provider,
        "provider_contact_id": native_id,
        "satellite_id": satellite_id,
        "ground_station_id": station_id,
        "status": status,
        "commitment": Commitment.COMMITTED,
        "window_kind": WindowKind.RESERVATION,
        "planned_aos": aos,
        "planned_los": aos + timedelta(minutes=minutes),
    }
    payload.update(overrides)
    return Contact.model_validate(payload)


def dataset(*contacts: Contact, satellites: list[Satellite] | None = None) -> CanonicalDataset:
    sats = satellites if satellites is not None else [satellite()]
    stations = []
    seen: set[str] = set()
    for item in contacts:
        if item.ground_station_id not in seen:
            seen.add(item.ground_station_id)
            network = item.provider
            stations.append(
                station(
                    network=network,
                    code=item.ground_station_id.rsplit(":", 1)[-1],
                    id=item.ground_station_id,
                )
            )
    return CanonicalDataset(
        schema_version=SCHEMA_VERSION,
        kind="provider_export",
        generated_at=T0,
        sources=[],
        satellites=sats,
        ground_stations=stations,
        contacts=list(contacts),
        link_events=[],
        overlaps=[],
        issues=[],
    )
