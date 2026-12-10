"""Canonical dataset written by every adapter and by merge.

Timestamps are timezone-aware UTC and serialize with a ``Z`` suffix.
Angles are degrees, frequencies are hertz, rates are bits per second, and
data volumes are bytes. Absent optional fields were not in the source;
they are omitted from JSON rather than written as null.

``planned_aos`` / ``planned_los`` are the primary window. What that window
means depends on ``window_kind``:

* ``reservation`` — provider contact start/end (AWS Ground Station)
* ``scheduled_aos`` — a portal AOS/LOS pair (KSAT-style CSV)
* ``beginning_of_track`` — CCSDS beginningOfTrack/endOfTrack, which is not AOS

``actual_aos`` / ``actual_los`` are set only when the source reports a
measured time separately from the planned window.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PlainSerializer,
    field_validator,
    model_validator,
)

SCHEMA_VERSION: Literal["1.1.0"] = "1.1.0"


def _ensure_utc(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise ValueError("expected a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(UTC)


def _dump_utc(value: datetime) -> str:
    utc = value.astimezone(UTC)
    text = utc.isoformat(timespec="microseconds" if utc.microsecond else "seconds")
    return text.replace("+00:00", "Z")


UtcDateTime = Annotated[
    datetime,
    AfterValidator(_ensure_utc),
    PlainSerializer(_dump_utc, return_type=str, when_used="json"),
]


class ContactStatus(StrEnum):
    """Provider-neutral contact state."""

    AVAILABLE = "available"
    SCHEDULED = "scheduled"
    CANCELLED = "cancelled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    FAILED_TO_SCHEDULE = "failed_to_schedule"
    UNKNOWN = "unknown"


class Commitment(StrEnum):
    """How firm the reservation is, independent of execution status."""

    NONE = "none"
    TENTATIVE = "tentative"
    COMMITTED = "committed"


class WindowKind(StrEnum):
    """What ``planned_aos`` / ``planned_los`` were mapped from."""

    SCHEDULED_AOS = "scheduled_aos"
    RESERVATION = "reservation"
    BEGINNING_OF_TRACK = "beginning_of_track"


class RfBand(StrEnum):
    VHF = "VHF"
    UHF = "UHF"
    L = "L"
    S = "S"
    C = "C"
    X = "X"
    KU = "Ku"
    KA = "Ka"
    OPTICAL = "optical"
    UNKNOWN = "unknown"


class Polarization(StrEnum):
    RHCP = "RHCP"
    LHCP = "LHCP"
    LINEAR_H = "linear_horizontal"
    LINEAR_V = "linear_vertical"
    NONE = "none"
    UNKNOWN = "unknown"


class OrbitRegime(StrEnum):
    LEO = "leo"
    SSO = "sso"
    MEO = "meo"
    GEO = "geo"
    HEO = "heo"
    LUNAR = "lunar"
    UNKNOWN = "unknown"


class FailureCategory(StrEnum):
    """Keyword classification of ``failure_reason``. Not a vendor taxonomy."""

    RF_LOCK = "rf_lock"
    WEATHER = "weather"
    SCHEDULING = "scheduling"
    EPHEMERIS = "ephemeris"
    EQUIPMENT = "equipment"
    CUSTOMER = "customer"
    NO_FRAMES = "no_frames"
    MASK = "mask"
    UNKNOWN = "unknown"


class LinkEventKind(StrEnum):
    SAMPLE = "sample"
    CARRIER_LOCK = "carrier_lock"
    CARRIER_UNLOCK = "carrier_unlock"
    ANOMALY = "anomaly"


class IssueSeverity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


def _finite(value: float | None, field_name: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field_name} must be a finite number")
    return float(value)


def _non_empty(value: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("must not be empty")
    return value


class Satellite(BaseModel):
    """A spacecraft identity. Ids prefer ``norad:{catalog}`` when a catalog number is known."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(
        description="Stable id inside this dataset, typically norad:{id} or name:{slug}."
    )
    name: str = Field(description="Spacecraft name as carried by the source.")
    norad_id: int | None = Field(
        default=None, description="NORAD catalog number, when the source provides one."
    )
    cospar_id: str | None = Field(
        default=None, description="International designator, for example 2026-101A."
    )
    operator: str | None = Field(
        default=None, description="Operator name, when the source provides one."
    )
    orbit_regime: OrbitRegime | None = Field(
        default=None,
        description="Orbit regime only when the source states it. The adapter does not infer it.",
    )

    @field_validator("id", "name")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return _non_empty(value)

    @field_validator("norad_id")
    @classmethod
    def _norad(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if value < 1 or value >= 1_000_000:
            raise ValueError("norad_id must be in 1..999999")
        return value


class GroundStation(BaseModel):
    """An aperture when the source names an antenna, otherwise a site.

    v1 does not reconcile the same physical site across networks. A KSAT
    Svalbard record and a CCSDS Svalbard record stay two stations; pass-level
    duplicate detection is time-based on the spacecraft.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(description="Site name, for example Ohio 1 or Svalbard.")
    network: str = Field(description="Adapter or network id that reported the site.")
    site_code: str | None = Field(default=None, description="Provider site or aperture code.")
    antenna: str | None = Field(
        default=None, description="Antenna name when distinct from the site code."
    )
    latitude_deg: float | None = Field(default=None, description="WGS84 latitude in degrees.")
    longitude_deg: float | None = Field(default=None, description="WGS84 longitude in degrees.")
    altitude_m: float | None = Field(
        default=None, description="Altitude above the WGS84 ellipsoid, meters."
    )
    region: str | None = Field(
        default=None, description="Provider region string, copied through and not validated."
    )

    @field_validator("id", "name", "network")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return _non_empty(value)

    @field_validator("latitude_deg")
    @classmethod
    def _lat(cls, value: float | None) -> float | None:
        number = _finite(value, "latitude_deg")
        if number is not None and not -90.0 <= number <= 90.0:
            raise ValueError("latitude_deg must be between -90 and 90")
        return number

    @field_validator("longitude_deg")
    @classmethod
    def _lon(cls, value: float | None) -> float | None:
        number = _finite(value, "longitude_deg")
        if number is not None and not -180.0 <= number <= 180.0:
            raise ValueError("longitude_deg must be between -180 and 180")
        return number

    @field_validator("altitude_m")
    @classmethod
    def _alt(cls, value: float | None) -> float | None:
        number = _finite(value, "altitude_m")
        if number is not None and not -1000.0 <= number <= 20000.0:
            raise ValueError("altitude_m must be between -1000 and 20000")
        return number


class Contact(BaseModel):
    """One planned or executed contact (a pass) between a spacecraft and an aperture."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(description="Canonical id, {provider}:{provider_contact_id}.")
    provider: str
    provider_contact_id: str = Field(description="Identifier from the source record.")
    satellite_id: str
    ground_station_id: str
    status: ContactStatus
    commitment: Commitment = Commitment.NONE
    raw_status: str | None = Field(default=None, description="Provider status token, unmodified.")
    window_kind: WindowKind
    planned_aos: UtcDateTime = Field(description="Start of the primary window. See window_kind.")
    planned_los: UtcDateTime = Field(description="End of the primary window. See window_kind.")
    max_elevation_deg: float | None = Field(
        default=None,
        description="Maximum elevation in degrees. Predicted or reported, as the source gave it.",
    )
    aos_azimuth_deg: float | None = Field(
        default=None,
        description="Azimuth at window start, degrees clockwise from true north, [0, 360).",
    )
    los_azimuth_deg: float | None = Field(
        default=None,
        description="Azimuth at window end, degrees clockwise from true north, [0, 360).",
    )
    actual_aos: UtcDateTime | None = Field(
        default=None,
        description="Measured AOS, only when the source distinguishes it from the plan.",
    )
    actual_los: UtcDateTime | None = Field(
        default=None,
        description="Measured LOS, only when the source distinguishes it from the plan.",
    )
    visibility_start: UtcDateTime | None = Field(
        default=None, description="Mask-crossing visibility start, when the source provides it."
    )
    visibility_end: UtcDateTime | None = Field(
        default=None, description="Mask-crossing visibility end, when the source provides it."
    )
    setup_start: UtcDateTime | None = Field(
        default=None, description="Pre-pass setup start (AWS prePassStartTime)."
    )
    teardown_end: UtcDateTime | None = Field(
        default=None, description="Post-pass teardown end (AWS postPassEndTime)."
    )
    band: RfBand | None = None
    polarization: Polarization | None = None
    downlink_frequency_hz: float | None = None
    uplink_frequency_hz: float | None = None
    downlink_rate_bps: float | None = Field(
        default=None,
        description=(
            "Information rate in bit/s (decimal SI). Not the symbol rate and not "
            "the channel rate before coding."
        ),
    )
    uplink_rate_bps: float | None = Field(
        default=None,
        description="Information rate in bit/s (decimal SI), not the symbol rate.",
    )
    data_volume_bytes: int | None = Field(
        default=None,
        description="Bytes received. Zero is a reported empty pass, not an unknown volume.",
    )
    decoded_frame_count: int | None = None
    orbit_number: int | None = None
    service_type: str | None = Field(
        default=None,
        description="Provider service token, such as a CCSDS serviceType. Not inferred.",
    )
    failure_reason: str | None = Field(default=None, description="Provider text, unmodified.")
    failure_category: FailureCategory | None = Field(
        default=None,
        description="Keyword classification of failure_reason. Null when there is no reason.",
    )
    pass_group_id: str | None = Field(
        default=None,
        description="Shared id for contacts that are duplicate reports of one physical pass.",
    )

    @field_validator("id", "provider", "provider_contact_id", "satellite_id", "ground_station_id")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return _non_empty(value)

    @field_validator("max_elevation_deg")
    @classmethod
    def _elevation(cls, value: float | None) -> float | None:
        number = _finite(value, "max_elevation_deg")
        if number is not None and not -90.0 <= number <= 90.0:
            raise ValueError("max_elevation_deg must be between -90 and 90")
        return number

    @field_validator("aos_azimuth_deg", "los_azimuth_deg")
    @classmethod
    def _azimuth(cls, value: float | None) -> float | None:
        number = _finite(value, "azimuth")
        if number is not None and not 0.0 <= number < 360.0:
            raise ValueError("azimuth must be in [0, 360)")
        return number

    @field_validator("downlink_frequency_hz", "uplink_frequency_hz")
    @classmethod
    def _frequency(cls, value: float | None) -> float | None:
        number = _finite(value, "frequency")
        if number is not None and number <= 0:
            raise ValueError("frequency must be > 0 Hz")
        return number

    @field_validator("downlink_rate_bps", "uplink_rate_bps")
    @classmethod
    def _rate(cls, value: float | None) -> float | None:
        number = _finite(value, "data rate")
        if number is not None and number <= 0:
            raise ValueError("data rate must be > 0 bit/s")
        return number

    @field_validator("data_volume_bytes", "decoded_frame_count", "orbit_number")
    @classmethod
    def _non_negative_int(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("must be an integer >= 0")
        return value

    @model_validator(mode="after")
    def _windows(self) -> Contact:
        if self.planned_los <= self.planned_aos:
            raise ValueError("planned_los must be after planned_aos")
        if (
            self.actual_aos is not None
            and self.actual_los is not None
            and self.actual_los <= self.actual_aos
        ):
            raise ValueError("actual_los must be after actual_aos")
        if (
            self.visibility_start is not None
            and self.visibility_end is not None
            and self.visibility_end <= self.visibility_start
        ):
            raise ValueError("visibility_end must be after visibility_start")
        if (
            self.setup_start is not None
            and self.teardown_end is not None
            and self.teardown_end <= self.setup_start
        ):
            raise ValueError("teardown_end must be after setup_start")
        if self.setup_start is not None and self.setup_start > self.planned_aos:
            raise ValueError("setup_start must be at or before planned_aos")
        if self.teardown_end is not None and self.teardown_end < self.planned_los:
            raise ValueError("teardown_end must be at or after planned_los")
        return self


class LinkEvent(BaseModel):
    """One link or pointing sample associated with a contact.

    Samples are not synthesized. A ``carrier_locked`` flag on a sample is not
    promoted into a separate lock event unless the source reported one.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    contact_id: str
    timestamp: UtcDateTime
    kind: LinkEventKind = LinkEventKind.SAMPLE
    elevation_deg: float | None = None
    azimuth_deg: float | None = None
    eb_n0_db: float | None = Field(default=None, description="Eb/N0 in decibels. Not Es/N0.")
    rssi_dbm: float | None = Field(default=None, description="Received signal strength in dBm.")
    carrier_locked: bool | None = None
    bit_error_rate: float | None = None
    data_rate_bps: float | None = None
    message: str | None = None

    @field_validator("id", "contact_id")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return _non_empty(value)

    @field_validator("elevation_deg")
    @classmethod
    def _elevation(cls, value: float | None) -> float | None:
        number = _finite(value, "elevation_deg")
        if number is not None and not -90.0 <= number <= 90.0:
            raise ValueError("elevation_deg must be between -90 and 90")
        return number

    @field_validator("azimuth_deg")
    @classmethod
    def _azimuth(cls, value: float | None) -> float | None:
        number = _finite(value, "azimuth_deg")
        if number is not None and not 0.0 <= number < 360.0:
            raise ValueError("azimuth_deg must be in [0, 360)")
        return number

    @field_validator("eb_n0_db", "rssi_dbm")
    @classmethod
    def _db(cls, value: float | None) -> float | None:
        return _finite(value, "decibel quantity")

    @field_validator("bit_error_rate")
    @classmethod
    def _ber(cls, value: float | None) -> float | None:
        number = _finite(value, "bit_error_rate")
        if number is not None and not 0.0 <= number <= 1.0:
            raise ValueError("bit_error_rate must be between 0 and 1")
        return number

    @field_validator("data_rate_bps")
    @classmethod
    def _rate(cls, value: float | None) -> float | None:
        number = _finite(value, "data_rate_bps")
        if number is not None and number <= 0:
            raise ValueError("data_rate_bps must be > 0")
        return number


class OverlapKind(StrEnum):
    SAME_SPACECRAFT = "same_spacecraft"
    POSSIBLE_DUPLICATE = "possible_duplicate"
    STATION_CONFLICT = "station_conflict"
    OUTAGE_COLLISION = "outage_collision"


class OverlapDisposition(StrEnum):
    """Whether an overlap still needs an operator to act."""

    CONFLICT = "conflict"
    INFORMATIONAL = "informational"
    HISTORICAL = "historical"


class Overlap(BaseModel):
    """A relationship between contacts, or between a contact and an outage.

    ``possible_duplicate`` is one physical pass reported by two providers:
    the shared time is at least 80% of the shorter window and both apertures
    resolve to the same site. ``same_spacecraft`` is any other overlap of one
    spacecraft. It is a ``conflict`` only when both contacts use the same band
    and at least one is not already historical. ``station_conflict`` is two
    spacecraft on one antenna, including setup and teardown. ``outage_collision``
    is a contact that overlaps a station outage.
    """

    model_config = ConfigDict(extra="forbid")

    id: str
    kind: OverlapKind
    disposition: OverlapDisposition
    satellite_id: str | None = None
    ground_station_id: str | None = None
    outage_id: str | None = None
    contact_ids: list[str] = Field(min_length=1, max_length=2)
    start: UtcDateTime = Field(description="Start of the intersection.")
    end: UtcDateTime
    overlap_seconds: float = Field(description="Length of the intersection in seconds.")

    @field_validator("contact_ids")
    @classmethod
    def _sorted_ids(cls, value: list[str]) -> list[str]:
        if value != sorted(value):
            raise ValueError("contact_ids must be sorted")
        if any(not item.strip() for item in value):
            raise ValueError("contact_ids must not be empty")
        return value

    @field_validator("overlap_seconds")
    @classmethod
    def _seconds(cls, value: float) -> float:
        number = _finite(value, "overlap_seconds")
        if number is None or number < 0:
            raise ValueError("overlap_seconds must be >= 0")
        return number

    @model_validator(mode="after")
    def _interval(self) -> Overlap:
        if self.end < self.start:
            raise ValueError("overlap end must not be before start")
        if self.kind is OverlapKind.OUTAGE_COLLISION:
            if len(self.contact_ids) != 1 or not self.outage_id:
                raise ValueError("an outage collision references one contact and one outage")
        elif len(self.contact_ids) != 2:
            raise ValueError("this overlap references exactly two contacts")
        if self.overlap_seconds <= 0 and self.kind is not OverlapKind.POSSIBLE_DUPLICATE:
            raise ValueError("overlap must have positive duration")
        return self


class Issue(BaseModel):
    """One structured warning or error. Error severity means a record or file was rejected."""

    model_config = ConfigDict(extra="forbid")

    severity: IssueSeverity
    code: str
    message: str
    path: str | None = Field(
        default=None,
        description="Location in the source, such as contactList[0].startTime or line:4.",
    )
    provider: str | None = None
    record_id: str | None = None

    @field_validator("code", "message")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return _non_empty(value)


class SourceDescriptor(BaseModel):
    """Provenance for one input that contributed to a dataset."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    source_name: str | None = None
    media_type: str | None = None
    exported_at: UtcDateTime | None = Field(
        default=None, description="When this source was converted. Preserved across merge."
    )
    note: str | None = Field(
        default=None, description="Adapter assumption that should travel with the file."
    )
    time_scale: str | None = Field(
        default=None,
        description="Clock the source used before conversion to UTC: utc, gps, or tai.",
    )

    @field_validator("provider")
    @classmethod
    def _provider(cls, value: str) -> str:
        return _non_empty(value)


class StationOutage(BaseModel):
    """Time an aperture is not available to spacecraft, such as CCSDS UNALLOCATED."""

    model_config = ConfigDict(extra="forbid")

    id: str
    provider: str
    ground_station_id: str
    start: UtcDateTime
    end: UtcDateTime
    reason: str | None = None
    raw_user: str | None = Field(
        default=None, description="CCSDS user token, usually UNALLOCATED or PROVIDER-CSSS."
    )

    @field_validator("id", "provider", "ground_station_id")
    @classmethod
    def _required_text(cls, value: str) -> str:
        return _non_empty(value)

    @model_validator(mode="after")
    def _window(self) -> StationOutage:
        if self.end <= self.start:
            raise ValueError("outage end must be after start")
        return self


class CanonicalDataset(BaseModel):
    """The document other tools consume.

    ``kind`` is ``provider_export`` for one adapter run and ``merged_timeline``
    after ``merge``. The entity schema is the same either way, so a replay
    timeline, a scheduler, and a power model can share one reader.
    """

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.1.0"] = SCHEMA_VERSION
    kind: Literal["provider_export", "merged_timeline"]
    generated_at: UtcDateTime
    sources: list[SourceDescriptor]
    satellites: list[Satellite]
    ground_stations: list[GroundStation]
    contacts: list[Contact]
    link_events: list[LinkEvent]
    station_outages: list[StationOutage] = Field(default_factory=list)
    overlaps: list[Overlap]
    issues: list[Issue]


def format_issues(issues: list[Issue]) -> str:
    """Render issues the way the CLI prints them."""
    lines = [_format_issue(item) for item in issues]
    return "\n".join(lines) if lines else "no issues"


def _format_issue(item: Issue) -> str:
    location = f" at {item.path}" if item.path else ""
    record = f" [{item.record_id}]" if item.record_id else ""
    prefix = f"{item.provider}: " if item.provider else ""
    severity = (
        item.severity.value if isinstance(item.severity, IssueSeverity) else str(item.severity)
    )
    return f"{prefix}{severity}: {item.code}{location}{record}: {item.message}"


def dump_dataset(dataset: CanonicalDataset) -> str:
    """JSON text for a dataset. Null optional fields are omitted."""
    return dataset.model_dump_json(indent=2, exclude_none=True) + "\n"


def export_json_schema() -> dict[str, Any]:
    """JSON Schema (draft 2020-12) for :class:`CanonicalDataset`."""
    schema = CanonicalDataset.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "urn:gsda:schema:canonical-dataset:1.1.0"
    return schema
