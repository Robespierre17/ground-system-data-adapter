"""Timeline page, summary lines, and the site catalog."""

from __future__ import annotations

import json
from pathlib import Path

from tests.conftest import FIXTURES, NOW, ROOT

from gsda import convert, merge
from gsda.models import GroundStation
from gsda.sites import load_sites, resolve_site, same_physical_site
from gsda.summary import summarize
from gsda.timeline import render_timeline


def test_site_table_matches_the_fixture_copy_and_resolves_aliases() -> None:
    packaged = json.loads(Path(ROOT, "src/gsda/data/sites.json").read_text(encoding="utf-8"))[
        "sites"
    ]
    checked_in = json.loads((ROOT / "fixtures" / "sites.json").read_text(encoding="utf-8"))["sites"]
    assert packaged == checked_in
    assert {site.id for site in load_sites()} == {"svalbard", "troll", "punta-arenas", "singapore"}
    punta = GroundStation(
        id="gs:aws:punta",
        name="Punta Arenas 1",
        network="aws-ground-station",
    )
    svalbard = GroundStation(
        id="gs:ksat:sval",
        name="Svalbard",
        network="ksat",
        site_code="SVALSAT",
        latitude_deg=78.23,
        longitude_deg=15.41,
    )
    other = GroundStation(
        id="gs:ccsds:sval",
        name="Somewhere",
        network="ccsds",
        latitude_deg=78.2297,
        longitude_deg=15.4078,
    )
    assert resolve_site(punta) is not None and resolve_site(punta).id == "punta-arenas"
    assert same_physical_site(svalbard, other)


def test_timeline_html_contains_the_headline() -> None:
    merged = merge(
        [
            convert(
                "aws-ground-station",
                FIXTURES / "aws-ground-station" / "helios-week.json",
                now=NOW,
            ),
            convert("ksat", FIXTURES / "ksat" / "helios-week.csv", now=NOW),
            convert("ccsds-simple-schedule", FIXTURES / "ccsds" / "helios-week.xml", now=NOW),
        ],
        now=NOW,
    )
    lines = summarize(merged)
    page = render_timeline(merged)
    assert "paid twice" in "\n".join(lines)
    assert "maintenance" in "\n".join(lines)
    assert "GB of downlink lost" in "\n".join(lines)
    assert "minutes of station conflict" in "\n".join(lines)
    assert "<html" in page
    for line in lines:
        assert line in page
    assert "status-failed" in page
