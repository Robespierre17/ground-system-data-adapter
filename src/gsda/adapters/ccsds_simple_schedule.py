"""CCSDS 902.1-inspired simple schedule.

The information-model names follow CCSDS 902.1-B-1 (Cross Support Service
Management — Simple Schedule Format Specification): ``SimpleSchedule``,
``ScheduledPackage``, ``ScheduledActivity``, ``user``, ``beginningOfTrack``,
``endOfTrack``, ``apertureRef``, ``orbitNumber``, ``serviceType``, and
``activityStatus``. Times may be CCSDS ASCII Time Code A (ISO-8601) or Time
Code B (day-of-year, ``2027-018T02:14:22.000Z``).

This is a teaching subset. It is not valid against the normative schema
``902x01b1TC1-SmplSchd.xsd``, it does not apply the standard's inclusion
rules, and it does not implement service-package association. The file in
``fixtures/`` uses a GSDA namespace on purpose so it cannot be mistaken for
a conforming schedule.

``beginningOfTrack`` / ``endOfTrack`` map to the planned window with
``window_kind=beginning_of_track``. They are not AOS and are not copied into
``actual_aos``. ``COMMITTED`` and ``TENTATIVE`` describe commitment, not
whether the pass has been executed.

Extensions that 902.1 does not define, accepted when present and otherwise
left empty:

* package: ``noradId``, ``cosparId``, ``operator``, ``orbitRegime``
* activity: ``stationName``, ``band``, ``polarization``,
  ``downlinkFrequencyMHz``, ``uplinkFrequencyMHz``

``user`` values ``UNALLOCATED`` and ``PROVIDER-CSSS`` are not spacecraft and
are skipped with a warning, matching their meaning in the Recommended Standard.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import datetime
from xml.etree.ElementTree import Element

from pydantic import ValidationError

from gsda.assemble import Builder, pydantic_message
from gsda.codes import Code
from gsda.fields import (
    band,
    catalog_cospar,
    catalog_norad,
    frequency_hz,
    optional_int,
    orbit_regime,
    polarization,
    require_timestamp,
    text,
)
from gsda.models import (
    CanonicalDataset,
    Commitment,
    Contact,
    ContactStatus,
    GroundStation,
    Satellite,
    StationOutage,
    WindowKind,
)
from gsda.timeutil import TimeError, parse_timestamp
from gsda.vocab import canonical_satellite_id, canonical_station_id

_NOTE_PREFIX = (
    "Teaching subset inspired by CCSDS 902.1-B-1 Simple Schedule. "
    "Not valid against 902x01b1TC1-SmplSchd.xsd and not an agency ICD."
)
_NON_SPACECRAFT = {"unallocated", "provider-csss"}
_STATUS: dict[str, tuple[ContactStatus, Commitment]] = {
    "COMMITTED": (ContactStatus.SCHEDULED, Commitment.COMMITTED),
    "TENTATIVE": (ContactStatus.SCHEDULED, Commitment.TENTATIVE),
    "AVAILABLE": (ContactStatus.AVAILABLE, Commitment.NONE),
    "UNAVAILABLE": (ContactStatus.CANCELLED, Commitment.NONE),
}


class CcsdsSimpleScheduleAdapter:
    """Parse the CCSDS-inspired XML subset described in the module docstring."""

    name = "ccsds-simple-schedule"
    media_type = "application/xml"
    summary = (
        "XML subset using CCSDS 902.1-B-1 simple-schedule names "
        "(beginningOfTrack, apertureRef, activityStatus). Not a conforming 902.1 parser."
    )

    def build(
        self,
        data: bytes,
        *,
        source_name: str | None,
        now: datetime,
        duplicate_ratio: float,
    ) -> CanonicalDataset:
        root = _load(data, None)
        note = _NOTE_PREFIX
        if isinstance(root, str):
            builder = _builder(self, source_name, now, duplicate_ratio, note)
            builder.error(Code.PARSE_ERROR, root)
            return builder.finish()
        header = _child(root, "header")
        if header is None:
            header = _child(root, "SimpleScheduleHeader")
        header_note = _header_note(header)
        builder = _builder(self, source_name, now, duplicate_ratio, f"{note} {header_note}".strip())
        if header is not None:
            scale = _text(header, "timeScale")
            if scale:
                builder.time_scale = scale
        window = _header_window(builder, header)
        packages = _children(root, "ScheduledPackage")
        for index, package in enumerate(packages):
            _package(builder, package, index, window)
        return builder.finish()


def _builder(
    adapter: CcsdsSimpleScheduleAdapter,
    source_name: str | None,
    now: datetime,
    duplicate_ratio: float,
    note: str,
) -> Builder:
    return Builder(
        provider=adapter.name,
        source_name=source_name,
        media_type=adapter.media_type,
        now=now,
        note=note,
        duplicate_ratio=duplicate_ratio,
    )


def _load(data: bytes, _unused: object) -> Element | str:
    if b"<!DOCTYPE" in data.upper() or b"<!ENTITY" in data.upper():
        return "refusing XML that contains a DOCTYPE or ENTITY declaration"
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        return f"input is not UTF-8: {exc}"
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        return f"invalid XML: {exc}"
    if _local(root.tag) != "SimpleSchedule":
        return f"root element must be SimpleSchedule, found {_local(root.tag)!r}"
    return root


def _header_note(header: Element | None) -> str:
    if header is None:
        return ""
    status = _text(header, "simpleScheduleStatus") or _text(header, "status")
    originator = _text(header, "originator")
    parts = []
    if originator:
        parts.append(f"Originator {originator}.")
    if status:
        parts.append(f"Header status {status}.")
    return " ".join(parts)


def _header_window(
    builder: Builder,
    header: Element | None,
) -> tuple[datetime, datetime] | None:
    if header is None:
        return None
    start_text = _text(header, "startTime")
    end_text = _text(header, "endTime")
    if start_text is None and end_text is None:
        return None
    start = _header_time(builder, start_text, "header.startTime")
    end = _header_time(builder, end_text, "header.endTime")
    if start is None or end is None or end <= start:
        return None
    return start, end


def _header_time(builder: Builder, value: str | None, path: str) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_timestamp(value)
    except TimeError as exc:
        builder.warning(exc.code, f"{path}: {exc}; header window ignored", path=path)
        return None


def _package(
    builder: Builder,
    package: Element,
    index: int,
    window: tuple[datetime, datetime] | None,
) -> None:
    package_id = (
        _attr(package, "scheduledPackageId")
        or _text(package, "scheduledPackageId")
        or f"package-{index}"
    )
    path = f"ScheduledPackage[{package_id}]"
    user = _text(package, "user")
    if user is None:
        builder.error(
            Code.MISSING_FIELD, "user is required", path=f"{path}.user", record_id=package_id
        )
        return
    if user.casefold() in _NON_SPACECRAFT:
        _outages(builder, package, package_id, user, path)
        return
    activities = _children(package, "ScheduledActivity")
    if not activities:
        builder.error(
            Code.MISSING_FIELD,
            "ScheduledPackage has no ScheduledActivity",
            path=path,
            record_id=package_id,
        )
        return
    for activity_index, activity in enumerate(activities):
        parsed = _activity(
            builder,
            package,
            activity,
            package_id=package_id,
            user=user,
            activity_index=activity_index,
            window=window,
        )
        if parsed is None:
            continue
        satellite, station, contact = parsed
        builder.add_satellite(satellite)
        builder.add_station(station)
        builder.add_contact(contact)


def _outages(
    builder: Builder,
    package: Element,
    package_id: str,
    user: str,
    path: str,
) -> None:
    """Keep UNALLOCATED and PROVIDER-CSSS blocks as station outages."""
    activities = _children(package, "ScheduledActivity")
    if not activities:
        builder.error(
            Code.MISSING_FIELD,
            "non-spacecraft package has no ScheduledActivity",
            path=path,
            record_id=package_id,
        )
        return
    for activity_index, activity in enumerate(activities):
        activity_id = (
            _attr(activity, "scheduledActivityId")
            or _text(activity, "scheduledActivityId")
            or f"activity-{activity_index}"
        )
        native_id = f"{package_id}/{activity_id}"
        mark = builder.mark()
        start = require_timestamp(
            builder,
            _text(activity, "beginningOfTrack"),
            path=f"{path}.beginningOfTrack",
            record_id=native_id,
        )
        end = require_timestamp(
            builder,
            _text(activity, "endOfTrack"),
            path=f"{path}.endOfTrack",
            record_id=native_id,
        )
        if start is not None and end is not None and end <= start:
            builder.error(
                Code.INVALID_RECORD,
                "endOfTrack must be after beginningOfTrack",
                path=f"{path}.endOfTrack",
                record_id=native_id,
            )
        aperture = _text(activity, "apertureRef")
        station_name = _text(activity, "stationName")
        if aperture is None and station_name is None:
            builder.error(
                Code.MISSING_FIELD,
                "apertureRef or stationName is required",
                path=f"{path}.apertureRef",
                record_id=native_id,
            )
        if (
            builder.has_error_since(mark)
            or start is None
            or end is None
            or (aperture is None and station_name is None)
        ):
            continue
        display = station_name or aperture or ""
        station = GroundStation(
            id=canonical_station_id(builder.provider, site_code=aperture, name=display),
            name=display,
            network=builder.provider,
            site_code=aperture,
        )
        builder.add_station(station)
        builder.add_outage(
            StationOutage(
                id=f"{builder.provider}:{native_id}",
                provider=builder.provider,
                ground_station_id=station.id,
                start=start,
                end=end,
                reason=_text(activity, "serviceType"),
                raw_user=user,
            )
        )


def _activity(
    builder: Builder,
    package: Element,
    activity: Element,
    *,
    package_id: str,
    user: str,
    activity_index: int,
    window: tuple[datetime, datetime] | None,
) -> tuple[Satellite, GroundStation, Contact] | None:
    activity_id = (
        _attr(activity, "scheduledActivityId")
        or _text(activity, "scheduledActivityId")
        or f"activity-{activity_index}"
    )
    native_id = f"{package_id}/{activity_id}"
    path = f"ScheduledActivity[{native_id}]"
    mark = builder.mark()
    status_token = _text(activity, "activityStatus")
    if status_token is None:
        builder.error(
            Code.MISSING_FIELD,
            "activityStatus is required",
            path=f"{path}.activityStatus",
            record_id=native_id,
        )
        status, commitment = ContactStatus.UNKNOWN, Commitment.NONE
    else:
        mapped = _STATUS.get(status_token.upper())
        if mapped is None:
            builder.warning(
                Code.UNKNOWN_STATUS,
                f"unrecognized activityStatus {status_token!r}; stored as unknown",
                path=f"{path}.activityStatus",
                record_id=native_id,
            )
            status, commitment = ContactStatus.UNKNOWN, Commitment.NONE
        else:
            status, commitment = mapped
    aos = require_timestamp(
        builder,
        _text(activity, "beginningOfTrack"),
        path=f"{path}.beginningOfTrack",
        record_id=native_id,
    )
    los = require_timestamp(
        builder,
        _text(activity, "endOfTrack"),
        path=f"{path}.endOfTrack",
        record_id=native_id,
    )
    if aos is not None and los is not None and los <= aos:
        builder.error(
            Code.INVALID_RECORD,
            "endOfTrack must be after beginningOfTrack",
            path=f"{path}.endOfTrack",
            record_id=native_id,
        )
    aperture = _text(activity, "apertureRef")
    station_name = _text(activity, "stationName")
    if aperture is None and station_name is None:
        builder.error(
            Code.MISSING_FIELD,
            "apertureRef or stationName is required",
            path=f"{path}.apertureRef",
            record_id=native_id,
        )
    norad = catalog_norad(
        builder,
        _text(package, "noradId"),
        path=f"ScheduledPackage[{package_id}].noradId",
        record_id=native_id,
    )
    cospar = catalog_cospar(
        builder,
        _text(package, "cosparId"),
        path=f"ScheduledPackage[{package_id}].cosparId",
        record_id=native_id,
    )
    regime = orbit_regime(
        builder,
        _text(package, "orbitRegime"),
        path=f"ScheduledPackage[{package_id}].orbitRegime",
        record_id=native_id,
    )
    if (
        builder.has_error_since(mark)
        or aos is None
        or los is None
        or (aperture is None and station_name is None)
    ):
        return None
    if window is not None and (aos < window[0] or los > window[1]):
        builder.warning(
            Code.OUTSIDE_SCHEDULE_WINDOW,
            f"{native_id} falls outside the schedule header window",
            path=path,
            record_id=native_id,
        )
    display = station_name or aperture or ""
    satellite = Satellite(
        id=canonical_satellite_id(user, norad),
        name=user,
        norad_id=norad,
        cospar_id=cospar,
        operator=_text(package, "operator"),
        orbit_regime=regime,
    )
    station = GroundStation(
        id=canonical_station_id(builder.provider, site_code=aperture, name=display),
        name=display,
        network=builder.provider,
        site_code=aperture,
    )
    service = _text(activity, "serviceType")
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
            window_kind=WindowKind.BEGINNING_OF_TRACK,
            planned_aos=aos,
            planned_los=los,
            band=band(builder, _text(activity, "band"), path=f"{path}.band", record_id=native_id),
            polarization=polarization(
                builder,
                _text(activity, "polarization"),
                path=f"{path}.polarization",
                record_id=native_id,
            ),
            downlink_frequency_hz=frequency_hz(
                builder,
                _text(activity, "downlinkFrequencyMHz"),
                "MHz",
                path=f"{path}.downlinkFrequencyMHz",
                record_id=native_id,
            ),
            uplink_frequency_hz=frequency_hz(
                builder,
                _text(activity, "uplinkFrequencyMHz"),
                "MHz",
                path=f"{path}.uplinkFrequencyMHz",
                record_id=native_id,
            ),
            orbit_number=optional_int(
                builder,
                _text(activity, "orbitNumber"),
                path=f"{path}.orbitNumber",
                record_id=native_id,
                minimum=0,
                maximum=10**9,
            ),
            service_type=service.upper() if service else None,
        )
    except ValidationError as exc:
        builder.error(Code.INVALID_RECORD, pydantic_message(exc), path=path, record_id=native_id)
        return None
    if builder.has_error_since(mark):
        return None
    return satellite, station, contact


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _children(element: Element, name: str) -> list[Element]:
    return [child for child in list(element) if _local(child.tag) == name]


def _child(element: Element, name: str) -> Element | None:
    matches = _children(element, name)
    return matches[0] if matches else None


def _text(element: Element, name: str) -> str | None:
    found = _child(element, name)
    if found is None or found.text is None:
        return None
    return text(found.text)


def _attr(element: Element, name: str) -> str | None:
    for key, value in element.attrib.items():
        if _local(key) == name:
            return text(value)
    return None
