"""AWS Ground Station contact bundle.

The contact objects follow the public ``ContactData`` shape returned by
``ListContacts`` and ``DescribeContact``:

https://docs.aws.amazon.com/ground-station/latest/APIReference/API_ContactData.html

Assumptions, all of which are adapter policy rather than AWS behavior:

* Timestamps may be ISO-8601 or Unix seconds/milliseconds. The REST API
  documents a timestamp number; exported files are often ISO strings.
* Spacecraft name, NORAD id, COSPAR id, operator, and orbit regime are read
  from ``tags`` (``spacecraft``, ``noradId``, ``cosparId``, ``operator``,
  ``orbitRegime``). Tags are free-form in the real API. If no name tag is
  present, the satellite ARN's resource suffix is used as the name.
* ``startTime`` / ``endTime`` map to the planned window with
  ``window_kind=reservation``. They are not copied into ``actual_aos``.
* ``maximumElevation`` uses the public ``Elevation`` object (``DEGREE_ANGLE``
  or ``RADIAN``).
* ``downlinkSummary`` and ``linkSamples`` are operator extensions. ContactData
  does not include band, frequency, or byte counts; those live on the mission
  profile and in metrics. This adapter will not invent them when the extension
  is absent.
* ``downlinkSummary.centerFrequency`` and ``downlinkRate`` follow the public
  Frequency shape (``value`` + ``units``). ``bytesReceived`` may be a byte
  count or ``{value, units}``.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import ValidationError

from gsda.assemble import Builder, pydantic_message
from gsda.codes import Code
from gsda.fields import (
    azimuth_deg,
    band,
    catalog_cospar,
    catalog_norad,
    elevation_deg,
    failure,
    frequency_hz,
    optional_float,
    optional_int,
    optional_timestamp,
    orbit_regime,
    polarization,
    rate_bps,
    require_timestamp,
    text,
    volume_bytes,
)
from gsda.models import (
    CanonicalDataset,
    Commitment,
    Contact,
    ContactStatus,
    GroundStation,
    LinkEvent,
    LinkEventKind,
    OrbitRegime,
    Polarization,
    RfBand,
    Satellite,
    WindowKind,
)
from gsda.vocab import canonical_satellite_id, canonical_station_id, slug

_NOTE = (
    "Contact fields follow the public AWS Ground Station ContactData shape. "
    "downlinkSummary and linkSamples are GSDA operator extensions; "
    "ListContacts does not return data volume, band, or link samples."
)

_STATUS: dict[str, tuple[ContactStatus, Commitment]] = {
    "AVAILABLE": (ContactStatus.AVAILABLE, Commitment.NONE),
    "SCHEDULING": (ContactStatus.SCHEDULED, Commitment.TENTATIVE),
    "SCHEDULED": (ContactStatus.SCHEDULED, Commitment.COMMITTED),
    "CANCELLED": (ContactStatus.CANCELLED, Commitment.NONE),
    "CANCELLING": (ContactStatus.CANCELLED, Commitment.NONE),
    "AWS_CANCELLED": (ContactStatus.CANCELLED, Commitment.NONE),
    "PREPASS": (ContactStatus.IN_PROGRESS, Commitment.COMMITTED),
    "PASS": (ContactStatus.IN_PROGRESS, Commitment.COMMITTED),
    "POSTPASS": (ContactStatus.IN_PROGRESS, Commitment.COMMITTED),
    "COMPLETED": (ContactStatus.COMPLETED, Commitment.COMMITTED),
    "FAILED": (ContactStatus.FAILED, Commitment.COMMITTED),
    "FAILED_TO_SCHEDULE": (ContactStatus.FAILED_TO_SCHEDULE, Commitment.NONE),
    "AWS_FAILED": (ContactStatus.FAILED, Commitment.COMMITTED),
}

_KNOWN_TOP = {"contactList", "linkSamples", "gsdaFixture", "satellites", "timeScale"}
_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$",
    re.IGNORECASE,
)


@dataclass
class DownlinkFields:
    """Operator-joined downlink facts. Not part of ContactData."""

    band: RfBand | None = None
    polarization: Polarization | None = None
    frequency_hz: float | None = None
    rate_bps: float | None = None
    volume_bytes: int | None = None
    frame_count: int | None = None


@dataclass(frozen=True)
class _CatalogSat:
    norad: int | None


_LINK_KINDS = {kind.value: kind for kind in LinkEventKind}


class AwsGroundStationAdapter:
    """Parse an AWS Ground Station-style JSON bundle."""

    name = "aws-ground-station"
    media_type = "application/json"
    summary = (
        "JSON modeled on AWS Ground Station ContactData, plus an operator-joined "
        "downlink summary and link samples. Not an AWS SDK and not a live API client."
    )

    def build(
        self,
        data: bytes,
        *,
        source_name: str | None,
        now: datetime,
        duplicate_ratio: float,
    ) -> CanonicalDataset:
        builder = Builder(
            provider=self.name,
            source_name=source_name,
            media_type=self.media_type,
            now=now,
            note=_NOTE,
            duplicate_ratio=duplicate_ratio,
        )
        payload = _load(data, builder)
        if payload is None:
            return builder.finish()
        unknown = sorted(set(payload) - _KNOWN_TOP)
        if unknown:
            builder.warning(
                Code.UNKNOWN_FIELD,
                "ignored unknown top-level fields: " + ", ".join(unknown),
            )
        scale = text(payload.get("timeScale"))
        if scale:
            builder.time_scale = scale
        catalog = _satellite_catalog(builder, payload.get("satellites"))
        contacts = payload.get("contactList")
        if "contactList" not in payload:
            builder.error(Code.PARSE_ERROR, "contactList is required", path="contactList")
            return builder.finish()
        if not isinstance(contacts, list):
            builder.error(Code.PARSE_ERROR, "contactList must be an array", path="contactList")
            return builder.finish()

        native_ids: dict[str, str] = {}
        for index, raw in enumerate(contacts):
            parsed = _contact(builder, raw, index, catalog)
            if parsed is None:
                continue
            satellite, station, contact = parsed
            builder.add_satellite(satellite)
            builder.add_station(station)
            builder.add_contact(contact)
            native_ids[contact.provider_contact_id] = contact.id

        samples = payload.get("linkSamples", [])
        if samples is None:
            samples = []
        if not isinstance(samples, list):
            builder.error(Code.INVALID_TYPE, "linkSamples must be an array", path="linkSamples")
        else:
            counts: dict[str, int] = {}
            for index, raw in enumerate(samples):
                event = _sample(builder, raw, index, native_ids, counts)
                if event is not None:
                    builder.add_link(event)
        return builder.finish()


def _load(data: bytes, builder: Builder) -> dict[str, Any] | None:
    if b"<!DOCTYPE" in data[:1000].upper():
        builder.error(Code.PARSE_ERROR, "refusing input that contains a DOCTYPE declaration")
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        builder.error(Code.PARSE_ERROR, f"input is not UTF-8: {exc}")
        return None
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        builder.error(Code.PARSE_ERROR, f"invalid JSON: {exc}")
        return None
    if isinstance(payload, list):
        return {"contactList": payload}
    if not isinstance(payload, dict):
        builder.error(Code.PARSE_ERROR, "expected a JSON object or a list of contacts")
        return None
    return payload


def _contact(
    builder: Builder,
    raw: object,
    index: int,
    catalog: dict[str, _CatalogSat],
) -> tuple[Satellite, GroundStation, Contact] | None:
    path = f"contactList[{index}]"
    if not isinstance(raw, dict):
        builder.error(Code.INVALID_TYPE, f"{path} must be an object", path=path)
        return None
    mark = builder.mark()
    native_id = text(raw.get("contactId"))
    if native_id is None:
        builder.error(Code.MISSING_FIELD, "contactId is required", path=f"{path}.contactId")
        native_id = f"index-{index}"
    record_id = native_id
    status_token = text(raw.get("contactStatus"))
    if status_token is None:
        builder.error(
            Code.MISSING_FIELD,
            "contactStatus is required",
            path=f"{path}.contactStatus",
            record_id=record_id,
        )
        status, commitment = ContactStatus.UNKNOWN, Commitment.NONE
    else:
        mapped = _STATUS.get(status_token.upper())
        if mapped is None:
            builder.warning(
                Code.UNKNOWN_STATUS,
                f"unrecognized contactStatus {status_token!r}; stored as unknown",
                path=f"{path}.contactStatus",
                record_id=record_id,
            )
            status, commitment = ContactStatus.UNKNOWN, Commitment.NONE
        else:
            status, commitment = mapped

    planned_aos = require_timestamp(
        builder, raw.get("startTime"), path=f"{path}.startTime", record_id=record_id
    )
    planned_los = require_timestamp(
        builder, raw.get("endTime"), path=f"{path}.endTime", record_id=record_id
    )
    if planned_aos is not None and planned_los is not None and planned_los <= planned_aos:
        builder.error(
            Code.INVALID_RECORD,
            "endTime must be after startTime",
            path=f"{path}.endTime",
            record_id=record_id,
        )

    station_name = text(raw.get("groundStation"))
    if station_name is None:
        builder.error(
            Code.MISSING_FIELD,
            "groundStation is required",
            path=f"{path}.groundStation",
            record_id=record_id,
        )

    identity = _identity(builder, raw, catalog, path=path, record_id=record_id)
    elevation = _elevation(
        builder, raw.get("maximumElevation"), path=f"{path}.maximumElevation", record_id=record_id
    )
    summary = raw.get("downlinkSummary")
    rf = _downlink(builder, summary, path=f"{path}.downlinkSummary", record_id=record_id)
    reason = text(raw.get("errorMessage"))
    region = text(raw.get("region"))

    if builder.has_error_since(mark) or identity is None or station_name is None:
        return None
    if planned_aos is None or planned_los is None:
        return None

    name, norad, cospar, operator, regime = identity
    satellite = Satellite(
        id=canonical_satellite_id(name, norad),
        name=name,
        norad_id=norad,
        cospar_id=cospar,
        operator=operator,
        orbit_regime=regime,
    )
    station = GroundStation(
        id=canonical_station_id(builder.provider, site_code=slug(station_name), name=station_name),
        name=station_name,
        network=builder.provider,
        site_code=slug(station_name),
        region=region,
    )
    try:
        contact = Contact(
            id=f"{builder.provider}:{native_id}",
            provider=builder.provider,
            provider_contact_id=native_id,
            satellite_id=satellite.id,
            ground_station_id=station.id,
            status=status,
            commitment=commitment,
            raw_status=status_token,
            window_kind=WindowKind.RESERVATION,
            planned_aos=planned_aos,
            planned_los=planned_los,
            max_elevation_deg=elevation,
            visibility_start=optional_timestamp(
                builder,
                raw.get("visibilityStartTime"),
                path=f"{path}.visibilityStartTime",
                record_id=record_id,
            ),
            visibility_end=optional_timestamp(
                builder,
                raw.get("visibilityEndTime"),
                path=f"{path}.visibilityEndTime",
                record_id=record_id,
            ),
            setup_start=optional_timestamp(
                builder,
                raw.get("prePassStartTime"),
                path=f"{path}.prePassStartTime",
                record_id=record_id,
            ),
            teardown_end=optional_timestamp(
                builder,
                raw.get("postPassEndTime"),
                path=f"{path}.postPassEndTime",
                record_id=record_id,
            ),
            band=rf.band,
            polarization=rf.polarization,
            downlink_frequency_hz=rf.frequency_hz,
            downlink_rate_bps=rf.rate_bps,
            data_volume_bytes=rf.volume_bytes,
            decoded_frame_count=rf.frame_count,
            failure_reason=reason,
            failure_category=failure(reason),
        )
    except ValidationError as exc:
        builder.error(
            Code.INVALID_RECORD,
            pydantic_message(exc),
            path=path,
            record_id=record_id,
        )
        return None
    if builder.has_error_since(mark):
        return None
    return satellite, station, contact


def _satellite_catalog(builder: Builder, value: object) -> dict[str, _CatalogSat]:
    """Index a GetSatellite/ListSatellites-shaped block by ARN and satellite id."""
    catalog: dict[str, _CatalogSat] = {}
    if value is None:
        return catalog
    if not isinstance(value, list):
        builder.error(Code.INVALID_TYPE, "satellites must be an array", path="satellites")
        return catalog
    for index, item in enumerate(value):
        path = f"satellites[{index}]"
        if not isinstance(item, dict):
            builder.error(Code.INVALID_TYPE, f"{path} must be an object", path=path)
            continue
        norad = catalog_norad(
            builder,
            _first(item, "noradSatelliteID", "noradSatelliteId"),
            path=f"{path}.noradSatelliteID",
            record_id=None,
        )
        entry = _CatalogSat(norad=norad)
        arn = text(item.get("satelliteArn"))
        satellite_id = text(item.get("satelliteId"))
        if arn:
            catalog[arn] = entry
        if satellite_id:
            catalog[satellite_id] = entry
    return catalog


def _identity(
    builder: Builder,
    raw: dict[str, Any],
    catalog: dict[str, _CatalogSat],
    *,
    path: str,
    record_id: str,
) -> tuple[str, int | None, str | None, str | None, OrbitRegime | None] | None:
    tags = raw.get("tags") or {}
    if not isinstance(tags, dict):
        builder.error(
            Code.INVALID_TYPE, "tags must be an object", path=f"{path}.tags", record_id=record_id
        )
        tags = {}
    name = _tag(tags, "spacecraft") or _tag(tags, "satelliteName")
    arn = text(raw.get("satelliteArn"))
    entry = catalog.get(arn or "")
    if entry is None and arn is not None:
        entry = catalog.get(arn.rsplit("/", 1)[-1])
    norad_tag = catalog_norad(
        builder,
        _tag_raw(tags, "noradId", "norad_id"),
        path=f"{path}.tags.noradId",
        record_id=record_id,
    )
    norad_catalog = entry.norad if entry is not None else None
    if norad_catalog is not None and norad_tag is not None and norad_catalog != norad_tag:
        builder.warning(
            Code.SATELLITE_FIELD_CONFLICT,
            f"NORAD {norad_catalog} from the satellite catalog disagrees with tag {norad_tag}; "
            "kept the catalog value",
            path=f"{path}.tags.noradId",
            record_id=record_id,
        )
    norad = norad_catalog if norad_catalog is not None else norad_tag
    if name is None and norad is not None:
        name = f"NORAD {norad}"
    if name is None or _UUID.match(name):
        builder.error(
            Code.MISSING_FIELD,
            "spacecraft name must come from tags; a satellite ARN is an id, not a name",
            path=f"{path}.tags.spacecraft",
            record_id=record_id,
        )
        return None
    cospar = catalog_cospar(
        builder,
        _tag_raw(tags, "cosparId", "cospar_id"),
        path=f"{path}.tags.cosparId",
        record_id=record_id,
    )
    operator = _tag(tags, "operator")
    regime = orbit_regime(
        builder,
        _tag_raw(tags, "orbitRegime", "orbit_regime"),
        path=f"{path}.tags.orbitRegime",
        record_id=record_id,
    )
    return name, norad, cospar, operator, regime


def _tag(tags: dict[str, Any], key: str) -> str | None:
    value = tags.get(key)
    return text(value) if isinstance(value, str) else None


def _tag_raw(tags: dict[str, Any], *keys: str) -> object:
    for key in keys:
        if key in tags:
            return tags[key]
    return None


def _elevation(builder: Builder, value: object, *, path: str, record_id: str) -> float | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        builder.error(
            Code.INVALID_TYPE,
            f"{path} must be an object with value and unit",
            path=path,
            record_id=record_id,
        )
        return None
    return elevation_deg(
        builder,
        _first(value, "value", "Value"),
        _first(value, "unit", "units", "Unit", "Units"),
        path=path,
        record_id=record_id,
    )


def _downlink(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str,
) -> DownlinkFields:
    empty = DownlinkFields()
    if value is None:
        return empty
    if not isinstance(value, dict):
        builder.error(
            Code.INVALID_TYPE, f"{path} must be an object", path=path, record_id=record_id
        )
        return empty
    frequency = _first(value, "centerFrequency", "center_frequency")
    hertz: float | None
    if isinstance(frequency, dict):
        hertz = frequency_hz(
            builder,
            _first(frequency, "value", "Value"),
            str(_first(frequency, "units", "unit", "Units", "Unit") or ""),
            path=f"{path}.centerFrequency",
            record_id=record_id,
        )
    elif frequency is None:
        hertz = None
    else:
        builder.error(
            Code.INVALID_TYPE,
            f"{path}.centerFrequency must be an object with value and units",
            path=f"{path}.centerFrequency",
            record_id=record_id,
        )
        hertz = None
    rate_object = value.get("downlinkRate")
    rate: float | None
    if rate_object is None:
        rate = None
    elif isinstance(rate_object, dict):
        rate = rate_bps(
            builder,
            _first(rate_object, "value", "Value"),
            _first(rate_object, "units", "unit", "Units", "Unit"),
            path=f"{path}.downlinkRate",
            record_id=record_id,
        )
    else:
        builder.error(
            Code.INVALID_TYPE,
            f"{path}.downlinkRate must be an object with value and units",
            path=f"{path}.downlinkRate",
            record_id=record_id,
        )
        rate = None
    return DownlinkFields(
        band=band(builder, value.get("band"), path=f"{path}.band", record_id=record_id),
        polarization=polarization(
            builder, value.get("polarization"), path=f"{path}.polarization", record_id=record_id
        ),
        frequency_hz=hertz,
        rate_bps=rate,
        volume_bytes=_byte_count(
            builder, value.get("bytesReceived"), path=f"{path}.bytesReceived", record_id=record_id
        ),
        frame_count=optional_int(
            builder,
            value.get("decodedFrameCount"),
            path=f"{path}.decodedFrameCount",
            record_id=record_id,
            minimum=0,
            maximum=10**12,
        ),
    )


def _byte_count(builder: Builder, value: object, *, path: str, record_id: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, dict):
        unit = _first(value, "units", "unit", "Units", "Unit")
        return volume_bytes(
            builder,
            _first(value, "value", "Value"),
            unit if isinstance(unit, str) else None,
            path=path,
            record_id=record_id,
        )
    if isinstance(value, bool):
        builder.error(
            Code.INVALID_NUMBER, f"{path} must be a byte count", path=path, record_id=record_id
        )
        return None
    if isinstance(value, int):
        if value < 0:
            builder.error(Code.OUT_OF_RANGE, f"{path} must be >= 0", path=path, record_id=record_id)
            return None
        return value
    if isinstance(value, float):
        return volume_bytes(builder, value, "B", path=path, record_id=record_id)
    builder.error(
        Code.INVALID_TYPE,
        f"{path} must be a byte count or a value/units object",
        path=path,
        record_id=record_id,
    )
    return None


def _sample(
    builder: Builder,
    raw: object,
    index: int,
    native_ids: dict[str, str],
    counts: dict[str, int],
) -> LinkEvent | None:
    path = f"linkSamples[{index}]"
    if not isinstance(raw, dict):
        builder.error(Code.INVALID_TYPE, f"{path} must be an object", path=path)
        return None
    mark = builder.mark()
    native = text(raw.get("contactId"))
    if native is None:
        builder.error(Code.MISSING_FIELD, "contactId is required", path=f"{path}.contactId")
        return None
    canonical = native_ids.get(native)
    if canonical is None:
        builder.error(
            Code.ORPHAN_LINK_EVENT,
            f"link sample references unknown contact {native}",
            path=f"{path}.contactId",
            record_id=native,
        )
        return None
    timestamp = require_timestamp(
        builder, raw.get("timestamp"), path=f"{path}.timestamp", record_id=native
    )
    elevation = _angle(
        builder, raw.get("elevation"), path=f"{path}.elevation", record_id=native, kind="elevation"
    )
    azimuth = _angle(
        builder, raw.get("azimuth"), path=f"{path}.azimuth", record_id=native, kind="azimuth"
    )
    eb_n0 = optional_float(
        builder, _first(raw, "ebN0Db", "eb_n0_db"), path=f"{path}.ebN0Db", record_id=native
    )
    rssi = optional_float(
        builder, _first(raw, "rssiDbm", "rssi_dbm"), path=f"{path}.rssiDbm", record_id=native
    )
    locked = _bool(
        builder,
        _first(raw, "carrierLock", "carrier_locked"),
        path=f"{path}.carrierLock",
        record_id=native,
    )
    ber = optional_float(
        builder,
        _first(raw, "bitErrorRate", "bit_error_rate"),
        path=f"{path}.bitErrorRate",
        record_id=native,
    )
    kind = _link_kind(builder, raw.get("kind"), path=f"{path}.kind", record_id=native)
    message = text(raw.get("message"))
    if builder.has_error_since(mark) or timestamp is None or kind is None:
        return None
    counts[canonical] = counts.get(canonical, 0) + 1
    try:
        return LinkEvent(
            id=f"{canonical}:link:{counts[canonical]}",
            contact_id=canonical,
            timestamp=timestamp,
            kind=kind,
            elevation_deg=elevation,
            azimuth_deg=azimuth,
            eb_n0_db=eb_n0,
            rssi_dbm=rssi,
            carrier_locked=locked,
            bit_error_rate=ber,
            message=message,
        )
    except ValidationError as exc:
        builder.error(Code.INVALID_RECORD, pydantic_message(exc), path=path, record_id=native)
        return None


def _angle(
    builder: Builder,
    value: object,
    *,
    path: str,
    record_id: str,
    kind: str,
) -> float | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        builder.error(
            Code.INVALID_TYPE,
            f"{path} must be an object with value and unit",
            path=path,
            record_id=record_id,
        )
        return None
    amount = _first(value, "value", "Value")
    unit = _first(value, "unit", "units", "Unit", "Units")
    if kind == "azimuth":
        if amount is None:
            return None
        number = optional_float(builder, amount, path=path, record_id=record_id)
        if number is None or not isinstance(unit, str):
            if not isinstance(unit, str):
                builder.error(
                    Code.INVALID_UNIT, f"{path} is missing a unit", path=path, record_id=record_id
                )
            return None
        return azimuth_deg(builder, number, path=path, record_id=record_id, unit=unit)
    return elevation_deg(builder, amount, unit, path=path, record_id=record_id)


def _bool(builder: Builder, value: object, *, path: str, record_id: str) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    builder.error(Code.INVALID_TYPE, f"{path} must be a boolean", path=path, record_id=record_id)
    return None


def _link_kind(
    builder: Builder, value: object, *, path: str, record_id: str
) -> LinkEventKind | None:
    if value is None:
        return LinkEventKind.SAMPLE
    token = text(value)
    if token is None:
        builder.error(Code.INVALID_TYPE, f"{path} must be a string", path=path, record_id=record_id)
        return None
    kind = _LINK_KINDS.get(token.casefold())
    if kind is None:
        builder.error(
            Code.UNKNOWN_VALUE,
            f"{path}: unknown link event kind {token!r}",
            path=path,
            record_id=record_id,
        )
        return None
    return kind


def _first(mapping: dict[str, Any], *keys: str) -> object:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None
