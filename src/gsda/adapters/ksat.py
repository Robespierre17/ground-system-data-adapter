"""Synthetic KSAT-style portal CSV.

Kongsberg Satellite Services does not publish a booking-file schema this
adapter could copy. The columns below are a deliberate, documented export
shape for a polar-network portal: one row per pass, with AOS/LOS, a station,
and a post-pass result. Do not treat the file as an official KSAT product.

Column units that are fixed by the header:

* ``downlink_mhz`` and ``uplink_mhz`` are megahertz
* azimuth and ``max_elevation_deg`` are degrees
* latitude / longitude are degrees, altitude is meters

``data_volume`` / ``data_volume_unit`` and ``downlink_rate`` /
``downlink_rate_unit`` carry their unit in the row because portal exports
mix ``MiB``, ``MB``, and ``Mbit``. ``Mb`` is rejected as ambiguous.

Times are UTC when they include ``Z`` or an offset. A naive timestamp uses
the ``time_zone`` column (IANA name, or ``UTC``). The column is not applied
when the timestamp already has an offset; a disagreement is a warning.

``aos`` / ``los`` are the planned window (``window_kind=scheduled_aos``).
``actual_aos`` / ``actual_los`` are the measured times and stay null when
those columns are empty. A single AOS column is not copied into both.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime

from pydantic import ValidationError

from gsda.assemble import Builder, pydantic_message
from gsda.codes import Code
from gsda.fields import (
    azimuth_deg,
    band,
    catalog_cospar,
    catalog_norad,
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
    Satellite,
    WindowKind,
)
from gsda.vocab import canonical_satellite_id, canonical_station_id

_NOTE = (
    "Synthetic KSAT-style portal CSV, not a Kongsberg Satellite Services API. "
    "Column definitions and unit rules are in docs/providers.md."
)

_REQUIRED = ("pass_id", "spacecraft_name", "aos", "los", "booking_status")
_KNOWN = {
    *_REQUIRED,
    "norad_id",
    "cospar_id",
    "operator",
    "orbit_regime",
    "station_code",
    "station_name",
    "latitude_deg",
    "longitude_deg",
    "altitude_m",
    "antenna",
    "orbit",
    "actual_aos",
    "actual_los",
    "aos_azimuth_deg",
    "los_azimuth_deg",
    "max_elevation_deg",
    "band",
    "polarization",
    "downlink_mhz",
    "uplink_mhz",
    "result",
    "data_volume",
    "data_volume_unit",
    "downlink_rate",
    "downlink_rate_unit",
    "uplink_rate",
    "uplink_rate_unit",
    "failure_reason",
    "time_zone",
    "time_scale",
}


class KsatAdapter:
    """Parse the synthetic KSAT-style CSV described in the module docstring."""

    name = "ksat"
    media_type = "text/csv"
    summary = (
        "Synthetic polar-network booking CSV (AOS/LOS, station, result, volume). "
        "Inspired by the kind of portal export KSAT customers work with, not by a published API."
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
        rows = _rows(data, builder)
        if rows is None:
            return builder.finish()
        scales = {text(row.get("time_scale")) for _, row in rows}
        scales.discard(None)
        if len(scales) == 1:
            builder.time_scale = next(iter(scales))
        elif len(scales) > 1:
            builder.warning(
                Code.INVALID_TIMEZONE,
                "time_scale disagrees across rows; left the file on UTC",
            )
        for line, row in rows:
            parsed = _row(builder, row, line)
            if parsed is None:
                continue
            satellite, station, contact = parsed
            builder.add_satellite(satellite)
            builder.add_station(station)
            builder.add_contact(contact)
        return builder.finish()


def _rows(data: bytes, builder: Builder) -> list[tuple[int, dict[str, str]]] | None:
    if b"<!DOCTYPE" in data[:1000].upper():
        builder.error(Code.PARSE_ERROR, "refusing input that contains a DOCTYPE declaration")
        return None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        builder.error(Code.PARSE_ERROR, f"input is not UTF-8: {exc}")
        return None
    if not text.strip():
        builder.error(Code.PARSE_ERROR, "CSV file is empty")
        return None
    # A leading '#' line is a human disclaimer, not a header. Real portal
    # exports will not have one; the synthetic fixtures do.
    body = "".join(
        line for line in text.splitlines(keepends=True) if not line.lstrip().startswith("#")
    )
    reader = csv.DictReader(io.StringIO(body), restkey="_extra", restval="")
    if not reader.fieldnames:
        builder.error(Code.PARSE_ERROR, "CSV header is missing")
        return None
    fields = [name.strip() for name in reader.fieldnames if name is not None and name.strip()]
    missing = [name for name in _REQUIRED if name not in fields]
    if "station_name" not in fields and "station_code" not in fields:
        missing.append("station_name or station_code")
    if missing:
        builder.error(
            Code.MISSING_COLUMN,
            "CSV is missing required columns: " + ", ".join(missing),
        )
        return None
    unknown = [name for name in fields if name not in _KNOWN and name != "_extra"]
    if unknown:
        builder.warning(
            Code.UNKNOWN_FIELD,
            "ignored unknown columns: " + ", ".join(unknown),
        )
    parsed: list[tuple[int, dict[str, str]]] = []
    for line, raw in enumerate(reader, start=2):
        row = {key.strip(): (value or "") for key, value in raw.items() if key is not None}
        extra = raw.get("_extra")
        if extra:
            builder.error(
                Code.INVALID_RECORD,
                f"line {line} has more columns than the header",
                path=f"line:{line}",
            )
            continue
        if not any(value.strip() for value in row.values() if isinstance(value, str)):
            continue
        parsed.append((line, row))
    return parsed


def _row(
    builder: Builder,
    row: dict[str, str],
    line: int,
) -> tuple[Satellite, GroundStation, Contact] | None:
    path = f"line:{line}"
    mark = builder.mark()
    native_id = text(row.get("pass_id"))
    if native_id is None:
        builder.error(Code.MISSING_FIELD, "pass_id is required", path=path)
        native_id = f"line-{line}"
    name = text(row.get("spacecraft_name"))
    if name is None:
        builder.error(
            Code.MISSING_FIELD, "spacecraft_name is required", path=path, record_id=native_id
        )
    station_name = text(row.get("station_name"))
    station_code = text(row.get("station_code"))
    if station_name is None and station_code is None:
        builder.error(
            Code.MISSING_FIELD,
            "station_name or station_code is required",
            path=path,
            record_id=native_id,
        )
    zone = text(row.get("time_zone"))
    aos = require_timestamp(
        builder,
        row.get("aos"),
        path=f"{path}.aos",
        record_id=native_id,
        assume_tz=zone,
        zone_hint=zone,
    )
    los = require_timestamp(
        builder,
        row.get("los"),
        path=f"{path}.los",
        record_id=native_id,
        assume_tz=zone,
        zone_hint=zone,
    )
    if aos is not None and los is not None and los <= aos:
        builder.error(
            Code.INVALID_RECORD,
            "los must be after aos",
            path=f"{path}.los",
            record_id=native_id,
        )
    actual_aos = optional_timestamp(
        builder,
        row.get("actual_aos"),
        path=f"{path}.actual_aos",
        record_id=native_id,
        assume_tz=zone,
        zone_hint=zone,
    )
    actual_los = optional_timestamp(
        builder,
        row.get("actual_los"),
        path=f"{path}.actual_los",
        record_id=native_id,
        assume_tz=zone,
        zone_hint=zone,
    )
    if actual_aos is not None and actual_los is not None and actual_los <= actual_aos:
        builder.error(
            Code.INVALID_RECORD,
            "actual_los must be after actual_aos",
            path=f"{path}.actual_los",
            record_id=native_id,
        )
    booking = text(row.get("booking_status"))
    if booking is None:
        builder.error(
            Code.MISSING_FIELD, "booking_status is required", path=path, record_id=native_id
        )
        booking = ""
    result = text(row.get("result")) or ""
    mapped = _status(booking, result)
    if mapped is None:
        builder.warning(
            Code.UNKNOWN_STATUS,
            f"unrecognized booking/result {booking!r}/{result!r}; stored as unknown",
            path=path,
            record_id=native_id,
        )
        status, commitment = ContactStatus.UNKNOWN, Commitment.NONE
    else:
        status, commitment = mapped

    norad = catalog_norad(
        builder, row.get("norad_id"), path=f"{path}.norad_id", record_id=native_id
    )
    cospar = catalog_cospar(
        builder, row.get("cospar_id"), path=f"{path}.cospar_id", record_id=native_id
    )
    regime = orbit_regime(
        builder, row.get("orbit_regime"), path=f"{path}.orbit_regime", record_id=native_id
    )
    latitude = optional_float(
        builder, row.get("latitude_deg"), path=f"{path}.latitude_deg", record_id=native_id
    )
    longitude = optional_float(
        builder, row.get("longitude_deg"), path=f"{path}.longitude_deg", record_id=native_id
    )
    altitude = optional_float(
        builder, row.get("altitude_m"), path=f"{path}.altitude_m", record_id=native_id
    )
    _check_coordinate(builder, latitude, -90, 90, "latitude_deg", path, native_id)
    _check_coordinate(builder, longitude, -180, 180, "longitude_deg", path, native_id)
    _check_coordinate(builder, altitude, -1000, 20000, "altitude_m", path, native_id)
    elevation = optional_float(
        builder, row.get("max_elevation_deg"), path=f"{path}.max_elevation_deg", record_id=native_id
    )
    if elevation is not None and not -90.0 <= elevation <= 90.0:
        builder.error(
            Code.OUT_OF_RANGE,
            f"max_elevation_deg {elevation} is outside [-90, 90]",
            path=f"{path}.max_elevation_deg",
            record_id=native_id,
        )
    reason = text(row.get("failure_reason"))
    volume = volume_bytes(
        builder,
        row.get("data_volume"),
        row.get("data_volume_unit"),
        path=f"{path}.data_volume",
        record_id=native_id,
    )
    downlink = rate_bps(
        builder,
        row.get("downlink_rate"),
        row.get("downlink_rate_unit"),
        path=f"{path}.downlink_rate",
        record_id=native_id,
    )
    uplink = rate_bps(
        builder,
        row.get("uplink_rate"),
        row.get("uplink_rate_unit"),
        path=f"{path}.uplink_rate",
        record_id=native_id,
    )

    if (
        builder.has_error_since(mark)
        or name is None
        or aos is None
        or los is None
        or (station_name is None and station_code is None)
    ):
        return None

    display_name = station_name or station_code or ""
    antenna = text(row.get("antenna"))
    satellite = Satellite(
        id=canonical_satellite_id(name, norad),
        name=name,
        norad_id=norad,
        cospar_id=cospar,
        operator=text(row.get("operator")),
        orbit_regime=regime,
    )
    station = GroundStation(
        id=canonical_station_id(
            builder.provider,
            site_code=station_code,
            name=display_name,
            antenna=antenna,
        ),
        name=display_name,
        network=builder.provider,
        site_code=station_code,
        antenna=antenna,
        latitude_deg=latitude,
        longitude_deg=longitude,
        altitude_m=altitude,
    )
    raw_status = f"{booking.upper()}/{result.upper()}" if result else booking.upper()
    try:
        contact = Contact(
            id=f"{builder.provider}:{native_id}",
            provider=builder.provider,
            provider_contact_id=native_id,
            satellite_id=satellite.id,
            ground_station_id=station.id,
            status=status,
            commitment=commitment,
            raw_status=raw_status,
            window_kind=WindowKind.SCHEDULED_AOS,
            planned_aos=aos,
            planned_los=los,
            actual_aos=actual_aos,
            actual_los=actual_los,
            max_elevation_deg=elevation,
            aos_azimuth_deg=azimuth_deg(
                builder,
                row.get("aos_azimuth_deg"),
                path=f"{path}.aos_azimuth_deg",
                record_id=native_id,
            ),
            los_azimuth_deg=azimuth_deg(
                builder,
                row.get("los_azimuth_deg"),
                path=f"{path}.los_azimuth_deg",
                record_id=native_id,
            ),
            band=band(builder, row.get("band"), path=f"{path}.band", record_id=native_id),
            polarization=polarization(
                builder, row.get("polarization"), path=f"{path}.polarization", record_id=native_id
            ),
            downlink_frequency_hz=frequency_hz(
                builder,
                row.get("downlink_mhz"),
                "MHz",
                path=f"{path}.downlink_mhz",
                record_id=native_id,
            ),
            uplink_frequency_hz=frequency_hz(
                builder,
                row.get("uplink_mhz"),
                "MHz",
                path=f"{path}.uplink_mhz",
                record_id=native_id,
            ),
            downlink_rate_bps=downlink,
            uplink_rate_bps=uplink,
            data_volume_bytes=volume,
            orbit_number=optional_int(
                builder,
                row.get("orbit"),
                path=f"{path}.orbit",
                record_id=native_id,
                minimum=0,
                maximum=10**9,
            ),
            failure_reason=reason,
            failure_category=failure(reason),
        )
    except ValidationError as exc:
        builder.error(Code.INVALID_RECORD, pydantic_message(exc), path=path, record_id=native_id)
        return None
    if builder.has_error_since(mark):
        return None
    return satellite, station, contact


def _status(booking: str, result: str) -> tuple[ContactStatus, Commitment] | None:
    booked = booking.strip().upper()
    outcome = result.strip().upper()
    if booked == "REJECTED" or outcome == "REJECTED":
        return ContactStatus.FAILED_TO_SCHEDULE, Commitment.NONE
    if booked == "CANCELLED" or outcome == "CANCELLED":
        return ContactStatus.CANCELLED, Commitment.NONE
    if outcome == "SUCCESS":
        return ContactStatus.COMPLETED, Commitment.COMMITTED
    if outcome == "PARTIAL":
        return ContactStatus.PARTIAL, Commitment.COMMITTED
    if outcome in {"FAILED", "NO_LOCK"}:
        return ContactStatus.FAILED, Commitment.COMMITTED
    if outcome == "":
        if booked == "CONFIRMED":
            return ContactStatus.SCHEDULED, Commitment.COMMITTED
        if booked == "REQUESTED":
            return ContactStatus.SCHEDULED, Commitment.TENTATIVE
    return None


def _check_coordinate(
    builder: Builder,
    value: float | None,
    low: float,
    high: float,
    field: str,
    path: str,
    record_id: str,
) -> None:
    if value is not None and not low <= value <= high:
        builder.error(
            Code.OUT_OF_RANGE,
            f"{field} {value} is outside [{low:g}, {high:g}]",
            path=f"{path}.{field}",
            record_id=record_id,
        )
