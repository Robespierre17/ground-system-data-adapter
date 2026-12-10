"""One self-contained HTML timeline for a booth screen or a phone.

Stations are rows. Passes are bars. The page does not load anything else.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from html import escape

from gsda.models import CanonicalDataset, Contact, ContactStatus, OverlapKind
from gsda.summary import summarize

_STATUS_LABEL = {
    ContactStatus.COMPLETED: "Completed",
    ContactStatus.PARTIAL: "Partial",
    ContactStatus.FAILED: "Failed",
    ContactStatus.SCHEDULED: "Scheduled",
    ContactStatus.CANCELLED: "Cancelled",
    ContactStatus.FAILED_TO_SCHEDULE: "Rejected",
    ContactStatus.IN_PROGRESS: "In pass",
    ContactStatus.AVAILABLE: "Available",
    ContactStatus.UNKNOWN: "Unknown",
}


def render_timeline(dataset: CanonicalDataset) -> str:
    """Return a complete HTML document for ``dataset``."""
    headlines = summarize(dataset)
    span = _span(dataset)
    rows = _rows(dataset, span)
    title = _title(dataset, span)
    head_html = "".join(f"<li>{escape(line)}</li>" for line in headlines)
    legend = "".join(
        f'<span class="swatch status-{status.value}"></span>{escape(label)}'
        for status, label in _STATUS_LABEL.items()
        if status
        in {
            ContactStatus.COMPLETED,
            ContactStatus.PARTIAL,
            ContactStatus.FAILED,
            ContactStatus.SCHEDULED,
            ContactStatus.CANCELLED,
        }
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>
:root {{ color-scheme: light; font-family: "Segoe UI", Helvetica, sans-serif; }}
body {{ margin: 0; background: #f4f1ea; color: #1c1915; }}
header {{ padding: 1rem 1.1rem 0.6rem; }}
h1 {{ font-size: 1.35rem; margin: 0 0 0.4rem; font-weight: 650; }}
ul {{ margin: 0; padding-left: 1.1rem; }}
li {{ margin: 0.15rem 0; }}
.legend {{ display: flex; flex-wrap: wrap; gap: 0.7rem; padding: 0.4rem 1.1rem 0.8rem; font-size: 0.85rem; }}
.swatch {{ display: inline-block; width: 0.8rem; height: 0.8rem; margin-right: 0.25rem; vertical-align: -1px; }}
.board {{ overflow-x: auto; padding: 0 0.6rem 1.5rem; }}
.axis, .row {{ display: grid; grid-template-columns: 9.5rem 1fr; gap: 0.4rem; align-items: center; min-width: 68rem; }}
.axis {{ color: #5c564c; font-size: 0.75rem; padding-bottom: 0.2rem; }}
.ticks {{ position: relative; height: 1rem; }}
.tick {{ position: absolute; transform: translateX(-50%); white-space: nowrap; }}
.row {{ min-height: 2.1rem; border-top: 1px solid #e2dcd0; }}
.name {{ font-size: 0.82rem; padding-right: 0.3rem; }}
.track {{ position: relative; height: 1.55rem; background: #ebe6dc; }}
.bar, .block {{ position: absolute; top: 0.28rem; height: 1rem; border-radius: 2px; min-width: 2px; }}
.block {{ top: 0.45rem; height: 0.65rem; background: repeating-linear-gradient(135deg, #6d6458, #6d6458 3px, #d9d3c7 3px, #d9d3c7 6px); }}
.bar {{ box-sizing: border-box; }}
.bar.dup {{ outline: 2px solid #111; outline-offset: 1px; }}
.bar.conflict {{ box-shadow: inset 0 -3px 0 #111; }}
.bar.outage {{ box-shadow: inset 0 3px 0 #8a5a00; }}
.status-completed {{ background: #2f7d4a; }}
.status-partial {{ background: #c4841d; }}
.status-failed {{ background: #b33a3a; }}
.status-scheduled {{ background: #2f5f9a; }}
.status-cancelled, .status-failed_to_schedule {{ background: #8a8f98; }}
.status-in_progress {{ background: #1f7a8c; }}
.status-available, .status-unknown {{ background: #6b7280; }}
footer {{ padding: 0 1.1rem 1.2rem; color: #5c564c; font-size: 0.8rem; }}
</style>
</head>
<body>
<header>
<h1>{escape(title)}</h1>
<ul>{head_html}</ul>
</header>
<div class="legend">{legend}
<span class="swatch" style="outline:2px solid #111"></span>Duplicate
<span class="swatch" style="background:#2f5f9a;box-shadow:inset 0 -3px 0 #111"></span>Antenna conflict
<span class="swatch" style="background:#2f5f9a;box-shadow:inset 0 3px 0 #8a5a00"></span>Hits maintenance
</div>
<div class="board">
{_axis(span)}
{rows}
</div>
<footer>Times are UTC. Bars use the planned window. A black outline is the same pass reported twice. Synthetic Helios Imaging data.</footer>
</body>
</html>
"""


def _title(dataset: CanonicalDataset, span: tuple[datetime, datetime] | None) -> str:
    operator = next((sat.operator for sat in dataset.satellites if sat.operator), None)
    who = operator or "Ground station"
    if span is None:
        return f"{who} timeline"
    start, end = span
    return f"{who} timeline, {start:%d %b}–{end:%d %b %Y} UTC"


def _span(dataset: CanonicalDataset) -> tuple[datetime, datetime] | None:
    instants: list[datetime] = []
    for contact in dataset.contacts:
        instants.extend((contact.planned_aos, contact.planned_los))
    for outage in dataset.station_outages:
        instants.extend((outage.start, outage.end))
    if not instants:
        return None
    return min(instants), max(instants)


def _axis(span: tuple[datetime, datetime] | None) -> str:
    if span is None:
        return ""
    start, end = span
    total = max((end - start).total_seconds(), 1.0)
    ticks: list[str] = []
    cursor = start.replace(minute=0, second=0, microsecond=0)
    if cursor < start:
        cursor += timedelta(hours=6)
    while cursor <= end:
        left = (cursor - start).total_seconds() / total * 100
        ticks.append(f'<span class="tick" style="left:{left:.4f}%">{cursor:%d %H:%M}</span>')
        cursor += timedelta(hours=12)
    return f'<div class="axis"><div></div><div class="ticks">{"".join(ticks)}</div></div>'


def _rows(dataset: CanonicalDataset, span: tuple[datetime, datetime] | None) -> str:
    if span is None:
        return "<p>No contacts.</p>"
    start, end = span
    total = max((end - start).total_seconds(), 1.0)
    flagged = _flags(dataset)
    grouped: dict[str, list[Contact]] = {}
    for contact in dataset.contacts:
        grouped.setdefault(contact.ground_station_id, []).append(contact)
    names = {
        station.id: f"{station.name} {station.antenna}".strip() if station.antenna else station.name
        for station in dataset.ground_stations
    }
    outages: dict[str, list[tuple[datetime, datetime, str]]] = {}
    for outage in dataset.station_outages:
        outages.setdefault(outage.ground_station_id, []).append(
            (outage.start, outage.end, outage.raw_user or "outage")
        )
    row_ids = sorted(set(grouped) | set(outages), key=lambda item: names.get(item, item))
    html: list[str] = []
    for station_id in row_ids:
        blocks = "".join(
            _box(span_start, span_end, start, total, "block", escape(label), "")
            for span_start, span_end, label in outages.get(station_id, [])
        )
        bars = "".join(
            _box(
                contact.planned_aos,
                contact.planned_los,
                start,
                total,
                f"bar status-{contact.status.value} {' '.join(flagged.get(contact.id, ()))}",
                _tip(contact),
                "",
            )
            for contact in grouped.get(station_id, [])
        )
        html.append(
            f'<div class="row"><div class="name">{escape(names.get(station_id, station_id))}</div>'
            f'<div class="track">{blocks}{bars}</div></div>'
        )
    return "\n".join(html)


def _box(
    start: datetime,
    end: datetime,
    origin: datetime,
    total: float,
    css: str,
    title: str,
    _body: str,
) -> str:
    left = (start - origin).total_seconds() / total * 100
    width = max((end - start).total_seconds() / total * 100, 0.15)
    return (
        f'<div class="{css.strip()}" style="left:{left:.4f}%;width:{width:.4f}%" '
        f'title="{escape(title)}"></div>'
    )


def _tip(contact: Contact) -> str:
    band = contact.band.value if contact.band else "band unset"
    return (
        f"{contact.provider_contact_id} {contact.status.value} {band} "
        f"{contact.planned_aos:%m-%d %H:%M}–{contact.planned_los:%H:%M}Z"
    )


def _flags(dataset: CanonicalDataset) -> dict[str, set[str]]:
    counts: dict[str, int] = {}
    for contact in dataset.contacts:
        if contact.pass_group_id:
            counts[contact.pass_group_id] = counts.get(contact.pass_group_id, 0) + 1
    flags: dict[str, set[str]] = {}
    for contact in dataset.contacts:
        if contact.pass_group_id and counts.get(contact.pass_group_id, 0) > 1:
            flags.setdefault(contact.id, set()).add("dup")
    for overlap in dataset.overlaps:
        if overlap.kind is OverlapKind.STATION_CONFLICT:
            for contact_id in overlap.contact_ids:
                flags.setdefault(contact_id, set()).add("conflict")
        elif overlap.kind is OverlapKind.OUTAGE_COLLISION:
            for contact_id in overlap.contact_ids:
                flags.setdefault(contact_id, set()).add("outage")
    return flags
