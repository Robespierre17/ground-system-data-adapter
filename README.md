# Ground Station Data Adapter

![Helios Imaging week](examples/timeline.png)

Live demo: https://robespierre17.github.io/ground-system-data-adapter/

Ground networks do not hand you the same pass record. GSDA turns an AWS-style contact export, a portal CSV, and a CCSDS-style schedule into one timeline: spacecraft, apertures, windows, link samples, duplicate reports, antenna clashes, and maintenance collisions.

The picture is a fictional Helios Imaging week, 18-24 January 2027, generated from two made-up sun-synchronous TLEs. `gsda merge` prints:

```text
8 Svalbard passes booked on two networks (paid twice)
3 Punta Arenas passes booked on two networks (paid twice)
1 committed pass collides with maintenance
25.33 GB of downlink lost to failed or partial passes
8 minutes of station conflict
```

## Run it

Python 3.11+. `uv sync --group dev` installs the package and everything the tests import, including typer, pytest, ruff, and mypy.

```bash
uv sync --group dev
uv run gsda convert ksat fixtures/synthetic/ksat/helios-week.csv -o /tmp/ksat.json
uv run gsda convert aws-ground-station fixtures/synthetic/aws-ground-station/helios-week.json -o /tmp/aws.json
uv run gsda convert ccsds-simple-schedule fixtures/synthetic/ccsds/helios-week.xml -o /tmp/ccsds.json
uv run gsda merge /tmp/ksat.json /tmp/aws.json /tmp/ccsds.json -o /tmp/helios.json
uv run gsda timeline /tmp/helios.json --html /tmp/helios.html
uv run pytest
```

`gsda summary /tmp/helios.json` prints the lines above. The checked-in page is [examples/helios-timeline.html](examples/helios-timeline.html).

## What the file means

Schema 1.1.0. Timestamps are UTC. Frequencies are hertz. `downlink_rate_bps` is the information rate, not the symbol rate. Volumes are bytes. `planned_aos` is a reservation, a mask AOS, or a CCSDS beginning-of-track, depending on `window_kind`. `actual_aos` is set only when the source measured it separately.

A `possible_duplicate` is one pass seen twice: different providers, the same site, and at least 80% of the shorter window in common. Reports of one pass share a `pass_group_id`. A `station_conflict` is two spacecraft on one antenna, including setup and teardown. An `outage_collision` is a pass on top of maintenance. Same-spacecraft overlaps are conflicts only when both use the same band and at least one is still open. Finished passes are marked historical.

Field mappings, the site table, and how to add a provider: [docs/providers.md](docs/providers.md), [docs/adding-a-provider.md](docs/adding-a-provider.md). What a replay tool and a scheduler should read: [docs/ROADMAP.md](docs/ROADMAP.md).

These fixtures are synthetic. They are not AWS, KSAT, or CCSDS products, and the site coordinates are not for pointing.

## Development

```bash
uv sync --locked --all-groups
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

Regenerate the week with `uv run python scripts/generate_helios_week.py` (skyfield is a dev dependency only). CI runs the checks above on Python 3.11, 3.12, and 3.13.
