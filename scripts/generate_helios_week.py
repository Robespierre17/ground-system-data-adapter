"""Dev-only generator for the synthetic Helios week.

Propagates two fictional sun-synchronous satellites with skyfield (SGP4) over
the site table and writes the three provider fixtures. skyfield is a
development dependency; the installed gsda package does not import it.

The products are synthetic. Coordinates come from fixtures/sites.json and are
not surveyed antenna positions.
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITES_PATH = ROOT / "fixtures" / "sites.json"
OUT = ROOT / "fixtures" / "synthetic"
WEEK_START = datetime(2027, 1, 18, tzinfo=UTC)
WEEK_END = WEEK_START + timedelta(days=7)
EXPORT_AT = datetime(2027, 1, 19, 12, tzinfo=UTC)
MAINTENANCE_START = datetime(2027, 1, 18, 4, tzinfo=UTC)
MAINTENANCE_END = datetime(2027, 1, 18, 5, tzinfo=UTC)

SATELLITES = {
    "HELIOS-1": {"norad": 99901, "cospar": "2026-101A", "raan": 40.0},
    "HELIOS-2": {"norad": 99902, "cospar": "2026-101B", "raan": 43.0},
}


@dataclass
class Pass:
    sat: str
    site_id: str
    aos: datetime
    los: datetime
    max_el: float
    aos_az: float
    los_az: float
    antenna: str


def main() -> None:
    from skyfield.api import EarthSatellite, load, wgs84

    sites = json.loads(SITES_PATH.read_text(encoding="utf-8"))["sites"]
    ts = load.timescale()
    mean_anomaly = _mean_anomaly_over_svalbard(ts, sites, EarthSatellite, wgs84)
    passes = _propagate(ts, sites, mean_anomaly, EarthSatellite, wgs84)
    _write_ksat(passes, sites)
    _write_ccsds(passes, sites)
    _write_aws(passes, sites)
    svalbard = [item for item in passes if item.site_id == "svalbard" and item.sat == "HELIOS-1"]
    by_day: dict[str, int] = {}
    for item in svalbard:
        by_day.setdefault(item.aos.strftime("%Y-%m-%d"), 0)
        by_day[item.aos.strftime("%Y-%m-%d")] += 1
    print(f"passes={len(passes)} helios-1 svalbard/day={by_day} mean_anomaly={mean_anomaly}")


def _mean_anomaly_over_svalbard(
    ts: object, sites: list[dict[str, object]], earth, wgs84: object
) -> float:
    svalbard = next(site for site in sites if site["id"] == "svalbard")
    for anomaly in range(0, 360, 3):
        passes = _passes_for(ts, "HELIOS-1", anomaly, [svalbard], earth, wgs84, days=1)
        for item in passes:
            if item.aos < MAINTENANCE_END and item.los > MAINTENANCE_START:
                return float(anomaly)
    raise SystemExit("could not place a Svalbard pass inside 04:00-05:00Z on 18 Jan 2027")


def _propagate(
    ts: object, sites: list[dict[str, object]], anomaly: float, earth: object, wgs84: object
) -> list[Pass]:
    found: list[Pass] = []
    for name in SATELLITES:
        sat_anomaly = anomaly if name == "HELIOS-1" else (anomaly + 8.0) % 360
        found.extend(_passes_for(ts, name, sat_anomaly, sites, earth, wgs84, days=7))
    found.sort(key=lambda item: (item.aos, item.sat, item.site_id))
    _share_antenna_on_conflicts(found)
    return found


def _passes_for(
    ts: object,
    name: str,
    anomaly: float,
    sites: list[dict[str, object]],
    earth: object,
    wgs84: object,
    days: int,
) -> list[Pass]:
    meta = SATELLITES[name]
    line1, line2 = _tle(meta["norad"], meta["cospar"], meta["raan"], anomaly)
    satellite = earth(line1, line2, name, ts)
    start = ts.utc(WEEK_START.year, WEEK_START.month, WEEK_START.day)
    stop = ts.utc(
        (WEEK_START + timedelta(days=days)).year,
        (WEEK_START + timedelta(days=days)).month,
        (WEEK_START + timedelta(days=days)).day,
    )
    passes: list[Pass] = []
    for site in sites:
        place = wgs84.latlon(
            site["latitude_deg"], site["longitude_deg"], elevation_m=site["altitude_m"]
        )
        times, events = satellite.find_events(
            place, start, stop, altitude_degrees=site["min_elevation_deg"]
        )
        rises = [index for index, event in enumerate(events) if event == 0]
        for index in rises:
            if index + 2 >= len(events) or events[index + 1] != 1 or events[index + 2] != 2:
                continue
            aos = _utc(times[index])
            culminate = times[index + 1]
            los = _utc(times[index + 2])
            if aos < WEEK_START or los > WEEK_START + timedelta(days=days):
                continue
            alt, _az, _distance = (satellite - place).at(culminate).altaz()
            _alt_rise, az_rise, _ = (satellite - place).at(times[index]).altaz()
            _alt_set, az_set, _ = (satellite - place).at(times[index + 2]).altaz()
            passes.append(
                Pass(
                    sat=name,
                    site_id=str(site["id"]),
                    aos=aos,
                    los=los,
                    max_el=float(alt.degrees),
                    aos_az=float(az_rise.degrees) % 360,
                    los_az=float(az_set.degrees) % 360,
                    antenna=_antenna(str(site["id"]), False),
                )
            )
    return passes


def _share_antenna_on_conflicts(passes: list[Pass]) -> None:
    """Put HELIOS-2 on the second dish, except for the longest shared visibility."""
    for item in passes:
        if item.sat == "HELIOS-2":
            item.antenna = _antenna(item.site_id, True)
    best: tuple[Pass, Pass, float] | None = None
    for left in passes:
        for right in passes:
            if left.sat == right.sat or left.site_id != right.site_id:
                continue
            shared = (min(left.los, right.los) - max(left.aos, right.aos)).total_seconds()
            if shared > 60 and (best is None or shared > best[2]):
                best = (left, right, shared)
    if best is None:
        return
    dish = _antenna(best[0].site_id, False)
    best[0].antenna = dish
    best[1].antenna = dish


def _antenna(site_id: str, alternate: bool) -> str:
    table = {
        "svalbard": ("SG-42", "SG-11"),
        "troll": ("TR-3", "TR-4"),
        "punta-arenas": ("PA-1", "PA-2"),
        "singapore": ("SN-2", "SN-3"),
    }
    primary, other = table[site_id]
    return other if alternate else primary


def _tle(norad: int, cospar: str, raan: float, anomaly: float) -> tuple[str, str]:
    del cospar
    # YYNNNAA, eight characters. 2026-101A -> 26101A.
    line1 = f"1 {norad:5d}U 26101A   27018.00000000  .00000000  00000-0  00000-0 0  999"
    line2 = (
        f"2 {norad:5d} {97.8:8.4f} {raan:8.4f} 0010000 {0.0:8.4f} {anomaly:8.4f} "
        f"{15.05:11.8f}{1:5d}"
    )
    return _fit(line1), _fit(line2)


def _fit(line: str) -> str:
    body = f"{line:<68}"[:68]
    total = 0
    for char in body:
        if char.isdigit():
            total += int(char)
        elif char == "-":
            total += 1
    return body + str(total % 10)


def _utc(moment: object) -> datetime:
    raw = moment.utc_datetime()
    if raw.tzinfo is None:
        return raw.replace(tzinfo=UTC)
    return raw.astimezone(UTC)


def _write_ksat(passes: list[Pass], sites: list[dict[str, object]]) -> None:
    by_id = {site["id"]: site for site in sites}
    path = OUT / "ksat" / "helios-week.csv"
    local_done = False
    rows: list[dict[str, str]] = []
    for index, item in enumerate(passes):
        site = by_id[item.site_id]
        band, rate = _rf(item)
        status, result, volume, reason = _outcome(item, index)
        aos, los, zone = item.aos, item.los, "UTC"
        if item.site_id == "svalbard" and not local_done and item.aos.month == 1:
            aos = item.aos.astimezone(_oslo()).replace(tzinfo=None)
            los = item.los.astimezone(_oslo()).replace(tzinfo=None)
            zone = "Europe/Oslo"
            local_done = True
        rows.append(
            {
                "pass_id": _ksat_id(item),
                "spacecraft_name": item.sat,
                "norad_id": str(SATELLITES[item.sat]["norad"]),
                "cospar_id": str(SATELLITES[item.sat]["cospar"]),
                "operator": "Helios Imaging",
                "orbit_regime": "sso",
                "station_code": _code(item.site_id),
                "station_name": str(site["name"]),
                "latitude_deg": f"{site['latitude_deg']}",
                "longitude_deg": f"{site['longitude_deg']}",
                "altitude_m": f"{site['altitude_m']}",
                "antenna": item.antenna,
                "orbit": str(18000 + index),
                "aos": _iso(aos, z=zone == "UTC"),
                "los": _iso(los, z=zone == "UTC"),
                "actual_aos": _iso(item.aos + timedelta(seconds=4)) if result == "PARTIAL" else "",
                "actual_los": _iso(item.los - timedelta(seconds=18)) if result == "PARTIAL" else "",
                "aos_azimuth_deg": f"{item.aos_az:.1f}",
                "los_azimuth_deg": f"{item.los_az:.1f}",
                "max_elevation_deg": f"{item.max_el:.1f}",
                "band": band,
                "polarization": "RHCP",
                "downlink_mhz": "2250" if band == "S" else "8212.5",
                "uplink_mhz": "2071.875" if band == "S" else "",
                "booking_status": status,
                "result": result,
                "data_volume": volume,
                "data_volume_unit": "B" if volume else "",
                "downlink_rate": f"{rate / 1e6:.1f}".rstrip("0").rstrip("."),
                "downlink_rate_unit": "Mbps",
                "failure_reason": reason,
                "time_zone": zone,
            }
        )
    rows.append(_rejected_row(by_id["singapore"]))
    header = list(rows[0].keys())
    with path.open("w", encoding="utf-8", newline="") as handle:
        handle.write(
            "# SYNTHETIC — generated by scripts/generate_helios_week.py. Not a KSAT file.\n"
        )
        writer = csv.DictWriter(handle, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _write_ccsds(passes: list[Pass], sites: list[dict[str, object]]) -> None:
    by_id = {site["id"]: site for site in sites}
    chunks = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<!-- SYNTHETIC. Generated teaching subset inspired by CCSDS 902.1-B-1.",
        "     Not valid against 902x01b1TC1-SmplSchd.xsd. Track times start 30-90 s",
        "     before the KSAT AOS of the same visibility. -->",
        '<SimpleSchedule xmlns="urn:gsda:synthetic:ccsds-simple-schedule:1.0">',
        "  <header>",
        "    <originator>HELIOS-OPS</originator>",
        "    <simpleScheduleStatus>RELEASED</simpleScheduleStatus>",
        f"    <startTime>{_iso(WEEK_START)}</startTime>",
        f"    <endTime>{_iso(WEEK_END)}</endTime>",
        "  </header>",
    ]
    chosen = _plan_subset(passes)
    for item in chosen:
        shift = _plan_shift(item)
        start = item.aos - shift
        end = item.los - shift
        meta = SATELLITES[item.sat]
        package = _ksat_id(item).lower()
        chunks.append(f'  <ScheduledPackage scheduledPackageId="pkg-{package}">')
        chunks.append(f"    <user>{item.sat}</user>")
        chunks.append(f"    <noradId>{meta['norad']}</noradId>")
        chunks.append(f"    <cosparId>{meta['cospar']}</cosparId>")
        chunks.append("    <operator>Helios Imaging</operator>")
        chunks.append("    <orbitRegime>sso</orbitRegime>")
        chunks.append('    <ScheduledActivity scheduledActivityId="act-track">')
        chunks.append("      <activityStatus>COMMITTED</activityStatus>")
        chunks.append(f"      <apertureRef>{_code(item.site_id)}-{item.antenna}</apertureRef>")
        chunks.append(f"      <stationName>{by_id[item.site_id]['name']}</stationName>")
        chunks.append(f"      <beginningOfTrack>{_doy(start)}</beginningOfTrack>")
        chunks.append(f"      <endOfTrack>{_doy(end)}</endOfTrack>")
        chunks.append("      <serviceType>TELEMETRY</serviceType>")
        chunks.append("    </ScheduledActivity>")
        chunks.append("  </ScheduledPackage>")
    chunks.extend(
        [
            '  <ScheduledPackage scheduledPackageId="pkg-singapore-tentative">',
            "    <user>HELIOS-2</user>",
            "    <noradId>99902</noradId>",
            "    <cosparId>2026-101B</cosparId>",
            "    <operator>Helios Imaging</operator>",
            "    <orbitRegime>sso</orbitRegime>",
            '    <ScheduledActivity scheduledActivityId="act-tentative">',
            "      <activityStatus>TENTATIVE</activityStatus>",
            "      <apertureRef>SNG-2</apertureRef>",
            "      <stationName>Singapore</stationName>",
            "      <beginningOfTrack>2027-01-22T13:05:00Z</beginningOfTrack>",
            "      <endOfTrack>2027-01-22T13:12:00Z</endOfTrack>",
            "      <serviceType>TELEMETRY</serviceType>",
            "    </ScheduledActivity>",
            "  </ScheduledPackage>",
            '  <ScheduledPackage scheduledPackageId="pkg-svalbard-maintenance">',
            "    <user>UNALLOCATED</user>",
            '    <ScheduledActivity scheduledActivityId="act-maint">',
            "      <activityStatus>UNAVAILABLE</activityStatus>",
            "      <apertureRef>SVALSAT-SG-42</apertureRef>",
            "      <stationName>Svalbard</stationName>",
            f"      <beginningOfTrack>{_iso(MAINTENANCE_START)}</beginningOfTrack>",
            f"      <endOfTrack>{_iso(MAINTENANCE_END)}</endOfTrack>",
            "      <serviceType>UNUSED</serviceType>",
            "    </ScheduledActivity>",
            "  </ScheduledPackage>",
            "</SimpleSchedule>",
            "",
        ]
    )
    (OUT / "ccsds" / "helios-week.xml").write_text("\n".join(chunks), encoding="utf-8")


def _write_aws(passes: list[Pass], sites: list[dict[str, object]]) -> None:
    by_id = {site["id"]: site for site in sites}
    punta = [item for item in passes if item.site_id == "punta-arenas" and item.sat == "HELIOS-1"]
    past = [item for item in punta if item.los <= EXPORT_AT]
    future = [item for item in punta if item.aos > EXPORT_AT]
    chosen = []
    if past:
        chosen.append(max(past, key=lambda item: item.max_el))
        others = [item for item in past if item is not chosen[0]]
        if others:
            chosen.append(min(others, key=lambda item: item.max_el))
    if future:
        chosen.append(max(future, key=lambda item: item.max_el))
    contacts = []
    samples = []
    failed_done = False
    for item in chosen:
        band, rate = _rf(item)
        contact_id = _aws_id(item)
        status = "SCHEDULED"
        error = None
        volume = None
        frames = None
        reservation_start = item.aos + timedelta(seconds=20)
        reservation_end = item.los - timedelta(seconds=15)
        if reservation_end <= reservation_start:
            reservation_start, reservation_end = item.aos, item.los
        if item.los <= EXPORT_AT:
            status = "COMPLETED"
            reserved = (reservation_end - reservation_start).total_seconds()
            volume = round(rate * reserved / 8.0 * 0.90)
            frames = max(1, volume // 12000)
        if (
            item.site_id == "punta-arenas"
            and item.los <= EXPORT_AT
            and not failed_done
            and band == "X"
        ):
            status = "FAILED"
            error = "Downlink carrier lock not achieved before LOS"
            volume = 0
            frames = 0
            failed_done = True
            samples.extend(_samples(contact_id, item, locked=False))
        elif status == "COMPLETED" and len(samples) < 4:
            samples.extend(_samples(contact_id, item, locked=True))
        record: dict[str, object] = {
            "contactId": contact_id,
            "contactStatus": status,
            "startTime": _iso(reservation_start),
            "endTime": _iso(reservation_end),
            "groundStation": f"{by_id[item.site_id]['name']} 1",
            "maximumElevation": {"unit": "DEGREE_ANGLE", "value": round(item.max_el, 1)},
            "satelliteArn": _arn(item.sat),
            "tags": {
                "spacecraft": item.sat,
                "noradId": str(SATELLITES[item.sat]["norad"]),
                "cosparId": SATELLITES[item.sat]["cospar"],
                "operator": "Helios Imaging",
                "orbitRegime": "sso",
            },
            "downlinkSummary": {
                "band": band,
                "polarization": "RIGHT_HAND",
                "centerFrequency": {"value": 2250 if band == "S" else 8212.5, "units": "MHz"},
                "downlinkRate": {"value": rate / 1e6, "units": "Mbps"},
            },
        }
        if volume is not None:
            summary = record["downlinkSummary"]
            assert isinstance(summary, dict)
            summary["bytesReceived"] = volume
            summary["decodedFrameCount"] = frames
        if error:
            record["errorMessage"] = error
        contacts.append(record)
    document = {
        "gsdaFixture": {
            "kind": "synthetic",
            "generatedBy": "scripts/generate_helios_week.py",
            "not": "An AWS API response. Contact fields follow ContactData; downlinkSummary and linkSamples are operator extensions.",
        },
        "satellites": [
            {
                "satelliteId": name.lower(),
                "satelliteArn": _arn(name),
                "noradSatelliteID": meta["norad"],
            }
            for name, meta in SATELLITES.items()
        ],
        "contactList": contacts,
        "linkSamples": samples,
    }
    path = OUT / "aws-ground-station" / "helios-week.json"
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def _rejected_row(site: dict[str, object]) -> dict[str, str]:
    return {
        "pass_id": "KS-REJECTED-SNG",
        "spacecraft_name": "HELIOS-2",
        "norad_id": "99902",
        "cospar_id": "2026-101B",
        "operator": "Helios Imaging",
        "orbit_regime": "sso",
        "station_code": "SNG",
        "station_name": str(site["name"]),
        "latitude_deg": f"{site['latitude_deg']}",
        "longitude_deg": f"{site['longitude_deg']}",
        "altitude_m": f"{site['altitude_m']}",
        "antenna": "SN-2",
        "orbit": "18100",
        "aos": "2027-01-22T13:05:00Z",
        "los": "2027-01-22T13:12:00Z",
        "actual_aos": "",
        "actual_los": "",
        "aos_azimuth_deg": "98.0",
        "los_azimuth_deg": "140.0",
        "max_elevation_deg": "3.2",
        "band": "X",
        "polarization": "RHCP",
        "downlink_mhz": "8212.5",
        "uplink_mhz": "",
        "booking_status": "REJECTED",
        "result": "",
        "data_volume": "",
        "data_volume_unit": "",
        "downlink_rate": "320",
        "downlink_rate_unit": "Mbps",
        "failure_reason": "Minimum elevation 3.2 deg is below the 5 deg station mask",
        "time_zone": "UTC",
    }


def _outcome(item: Pass, index: int) -> tuple[str, str, str, str]:
    if item.los > EXPORT_AT:
        return "CONFIRMED", "", "", ""
    band, rate = _rf(item)
    if item.site_id == "troll" and band == "X" and index % 17 == 0:
        return (
            "CONFIRMED",
            "PARTIAL",
            str(_bytes(rate, item, 0.85)),
            ("Frame sync lost for 90 s during peak; partial recording"),
        )
    if item.site_id == "svalbard" and band == "X" and item.sat == "HELIOS-1" and index % 11 == 0:
        return "CONFIRMED", "FAILED", "0", "Downlink carrier lock not achieved before LOS"
    return "CONFIRMED", "SUCCESS", str(_bytes(rate, item, 0.90)), ""


def _bytes(rate: float, item: Pass, fraction: float) -> int:
    duration = (item.los - item.aos).total_seconds()
    return round(rate * duration / 8.0 * fraction)


def _rf(item: Pass) -> tuple[str, float]:
    if item.site_id == "svalbard" and int(item.aos.timestamp()) % 2 == 0:
        return "S", 1_500_000
    if item.site_id in {"punta-arenas", "singapore"}:
        return "X", 320_000_000
    return "X", 150_000_000


def _plan_subset(passes: list[Pass]) -> list[Pass]:
    """One high pass per day plus whatever falls in the maintenance window."""
    best: dict[tuple[str, str], Pass] = {}
    forced: list[Pass] = []
    for item in passes:
        if item.site_id != "svalbard" or item.sat != "HELIOS-1":
            continue
        if item.aos < MAINTENANCE_END and item.los > MAINTENANCE_START:
            forced.append(item)
        if (item.los - item.aos).total_seconds() < 160:
            continue
        key = (item.sat, item.aos.strftime("%Y-%m-%d"))
        current = best.get(key)
        if current is None or item.max_el > current.max_el:
            best[key] = item
    selected = {id(item): item for item in list(best.values()) + forced}
    return sorted(selected.values(), key=lambda item: item.aos)


def _in_plan(item: Pass) -> bool:
    overlaps_maintenance = item.aos < MAINTENANCE_END and item.los > MAINTENANCE_START
    long_enough = (item.los - item.aos).total_seconds() >= 160
    return overlaps_maintenance or long_enough


def _plan_shift(item: Pass) -> timedelta:
    """30-90 s earlier than AOS, and never more than 15% of the window."""
    duration = (item.los - item.aos).total_seconds()
    seconds = min(90.0, max(30.0, 0.12 * duration))
    seconds = min(seconds, 0.15 * duration)
    return timedelta(seconds=round(seconds))


def _samples(contact_id: str, item: Pass, *, locked: bool) -> list[dict[str, object]]:
    samples = []
    duration = item.los - item.aos
    for step, fraction in enumerate((0.2, 0.45, 0.7), start=1):
        moment = item.aos + duration * fraction
        samples.append(
            {
                "contactId": contact_id,
                "timestamp": _iso(moment),
                "elevation": {"unit": "DEGREE_ANGLE", "value": round(item.max_el * fraction, 1)},
                "azimuth": {
                    "unit": "DEGREE_ANGLE",
                    "value": round((item.aos_az + 20 * step) % 360, 1),
                },
                "ebN0Db": 11.0 * fraction if locked else -1.0,
                "rssiDbm": -90.0 if locked else -116.0,
                "carrierLock": locked,
                "message": None if locked else "no carrier at expected frequency",
            }
        )
    return samples


def _ksat_id(item: Pass) -> str:
    return f"KS-{item.aos:%Y%m%dT%H%M%S}-{_code(item.site_id)}-{item.sat[-1]}"


def _aws_id(item: Pass) -> str:
    digest = hashlib.sha256(
        f"{item.sat}|{item.site_id}|{item.aos.isoformat()}".encode()
    ).hexdigest()
    return f"{digest[:8]}-{digest[8:12]}-4{digest[13:16]}-8{digest[17:20]}-{digest[20:32]}"


def _arn(name: str) -> str:
    return f"arn:aws:groundstation:us-east-2:123456789012:satellite/{name.lower()}"


def _code(site_id: str) -> str:
    return {"svalbard": "SVALSAT", "troll": "TROLL", "punta-arenas": "PUQ", "singapore": "SNG"}[
        site_id
    ]


def _iso(moment: datetime, *, z: bool = True) -> str:
    if not z:
        return moment.replace(microsecond=0).isoformat()
    return moment.astimezone(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def _doy(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%jT%H:%M:%S.000Z")


def _oslo() -> datetime.tzinfo:
    from zoneinfo import ZoneInfo

    return ZoneInfo("Europe/Oslo")


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    main()
