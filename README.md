# Ground Station Data Adapter

Ground networks do not hand you the same pass record.

AWS Ground Station returns a `ContactData` object: a reservation window, a
status, and a maximum elevation. A polar-network portal exports a CSV of
AOS/LOS, a station, and a byte count, sometimes in local time. A partner
agency sends a CCSDS simple schedule whose `beginningOfTrack` is not AOS and
whose `COMMITTED` means the booking is firm, not that the pass has happened.
The Ground Station Data Adapter (GSDA) turns those records into one canonical
dataset so the next tool can be written once.

This repository is a portfolio library for that job. The fixtures are
synthetic. The adapter is not an AWS SDK, not a KSAT client, and not a
conforming CCSDS 902.1 parser. Where a public document exists, the mapping
follows it and the README says what was assumed. See [docs/providers.md](docs/providers.md).

The dataset is the input for three follow-on projects: a satellite incident
replay timeline, a multi-network fleet downlink scheduler, and a lunar rover
power simulator. How each one should read the schema is in
[docs/ROADMAP.md](docs/ROADMAP.md).

## Quickstart

Requires Python 3.11+.

```bash
uv sync --group dev
uv run gsda providers
uv run gsda convert aws-ground-station fixtures/synthetic/aws-ground-station/helios-week.json -o /tmp/aws.json
uv run gsda convert ksat fixtures/synthetic/ksat/helios-week.csv -o /tmp/ksat.json
uv run gsda convert ccsds-simple-schedule fixtures/synthetic/ccsds/helios-week.xml -o /tmp/ccsds.json
uv run gsda merge /tmp/aws.json /tmp/ksat.json /tmp/ccsds.json -o /tmp/helios.json
uv run gsda validate /tmp/helios.json
```

The checked-in result of that merge, with `generated_at` fixed at
`2027-01-19T12:00:00Z`, is
[`examples/helios-merged-timeline.json`](examples/helios-merged-timeline.json).

From Python:

```python
from gsda import convert, merge

aws = convert("aws-ground-station", "fixtures/synthetic/aws-ground-station/helios-week.json")
ksat = convert("ksat", "fixtures/synthetic/ksat/helios-week.csv")
ccsds = convert("ccsds-simple-schedule", "fixtures/synthetic/ccsds/helios-week.xml")
timeline = merge([aws, ksat, ccsds])
```

Install the package without the fixtures with `pip install .` or `uv sync`.
The fixtures live in the git repository, not in the wheel.

## The story in the fixtures

Helios Imaging is fictional. HELIOS-1 and HELIOS-2 are sun-synchronous
spacecraft with NORAD numbers 99901 and 99902, which are not real catalog
numbers, and international designators 2026-101A and 2026-101B. The week of
18–21 January 2027 is a mix of plans and results:

- A S-band track at Svalbard is in the CCSDS schedule as day-of-year
  `2027-018T02:14:22Z` and in the CSV as `03:14` `Europe/Oslo`. Same pass.
  Merge marks it `possible_duplicate`.
- The same CSV says the Singapore X-band request was rejected for a station
  mask. The schedule still has that window as `TENTATIVE`. Merge keeps both
  and warns `duplicate_status_disagreement`.
- HELIOS-1 is booked to KSAT Punta Arenas and to AWS Punta Arenas on
  overlapping windows. That is a `same_spacecraft` overlap of 625 seconds,
  not a duplicate.
- The Ohio X-band contact fails with no carrier. Link samples stay unlocked
  and the volume is `0`, which means "reported empty", not "unknown".
- An `UNALLOCATED` maintenance block in the CCSDS file is skipped.

Angles in the fixtures are round numbers, not the output of a propagator.
Coordinates are rounded public-site figures, not surveyed positions.

## Canonical dataset

One schema covers a single provider export (`kind = provider_export`) and a
merged timeline (`kind = merged_timeline`). `gsda schema` writes the JSON
Schema. The checked-in copy is
[`schema/canonical-dataset-1.0.0.json`](schema/canonical-dataset-1.0.0.json)
(`urn:gsda:schema:canonical-dataset:1.0.0`).

| Field | Unit / form |
| --- | --- |
| Timestamps | UTC, serialized with a `Z` suffix |
| `max_elevation_deg`, azimuths | degrees; azimuth is `[0, 360)` |
| `downlink_frequency_hz`, `uplink_frequency_hz` | hertz |
| `downlink_rate_bps` | bits per second, decimal SI |
| `data_volume_bytes` | bytes; `0` is a reported empty pass |
| `eb_n0_db`, `rssi_dbm` | decibels, dBm |

Absent optional keys were not in the source. They are omitted, not written
as `null`.

`planned_aos` / `planned_los` are the primary window. `window_kind` says what
that window was:

| `window_kind` | Source |
| --- | --- |
| `reservation` | AWS contact `startTime` / `endTime` |
| `scheduled_aos` | Portal AOS/LOS |
| `beginning_of_track` | CCSDS `beginningOfTrack` / `endOfTrack`, which is not AOS |

`actual_aos` / `actual_los` are set only when the source has a measured time
separate from the plan. The Troll row in the CSV is four seconds late and
ends early. The AWS and CCSDS contacts leave the actuals empty on purpose.

`status` is what happened. `commitment` is how firm the booking is.
`raw_status` is the provider token, unmodified. `failure_category` is a
keyword heuristic over `failure_reason` (lock, mask, customer, weather, …).
The original sentence is the record; the category is a filter.

Spacecraft ids are `norad:{catalog}` when a catalog number is present,
otherwise `name:{normalized}`. `HELIOS-1` and `Helios 1` match. Two different
NORAD ids that share a name do not: merge warns `satellite_name_collision`
and keeps them apart.

Station ids are `gs:{provider}:{site}[:{antenna}]`. v1 does not decide that
KSAT's Svalbard and a CCSDS aperture at Svalbard are the same dish. Duplicate
detection is time-based on the spacecraft, not on the station name.

Overlaps:

| Kind | Meaning |
| --- | --- |
| `possible_duplicate` | Both endpoints lie within 60 seconds (change with `--duplicate-seconds`). Treat as one pass reported twice. |
| `same_spacecraft` | Any other positive overlap of active contacts: scheduled, in progress, completed, partial, or failed. |

Cancelled, available, and failed-to-schedule contacts do not raise
`same_spacecraft` overlaps. A rejected plan can still be a
`possible_duplicate` of a schedule entry.

## Architecture

```mermaid
flowchart LR
  aws["AWS-style JSON"] --> adapters["Provider adapters"]
  ksat["KSAT-style CSV"] --> adapters
  ccsds["CCSDS-inspired XML"] --> adapters
  adapters --> dataset["Canonical dataset"]
  dataset --> merge["merge"]
  merge --> timeline["Merged timeline"]
  timeline --> replay["Incident replay"]
  timeline --> scheduler["Fleet scheduler"]
  timeline --> power["Rover power model"]
```

```text
src/gsda/
  models.py        canonical records and the JSON Schema export
  fields.py        timestamps, units, bands; issues recorded here
  adapters/        one module per provider, registered in registry.py
  identity.py      satellite and station merge
  overlap.py       duplicate and same-spacecraft detection
  service.py       convert, merge, load_dataset
  cli.py           gsda
```

Strict mode is the default. Every bad field in a file is reported, then the
command exits 1 and writes nothing. `--lenient` writes the records that
parsed, keeps the errors inside `issues`, and still exits 1. Unreadable
input and a missing CSV column fail in both modes.

Exit codes: `0` success, `1` conversion or validation failure, `2` unknown
provider or bad usage.

## Time and units

| Input | Result |
| --- | --- |
| `2027-01-18T03:14:22Z`, `+01:00` | UTC |
| `2027-018T02:14:22.000Z` | CCSDS day-of-year, UTC |
| Unix seconds in `[1e9, 1e11)` or milliseconds in `[1e12, 1e14)` | UTC |
| Naive timestamp | Accepted only with an IANA zone or `UTC`. Otherwise `naive_timestamp` |

Leap-second `:60` is rejected. Resolution is microseconds.

`Mbps` is decimal bits per second. `MBps` and `MB/s` are bytes per second
and are multiplied by 8. `MB` is 10^6 bytes, `MiB` is 1024^2 bytes, `Mbit`
is 10^6 bits. `Mb` and `mb` are rejected as ambiguous. A volume that is not
an integer number of bytes is rounded and reported as `rounded_quantity`.

Elevation must fall in `[-90, 90]` after conversion to degrees. Azimuth is
wrapped into `[0, 360)`.

## CLI

```text
gsda providers
gsda convert PROVIDER INPUT [-o FILE] [--lenient] [--generated-at ISO] [--duplicate-seconds N]
gsda merge FILE [FILE ...] [-o FILE] [--generated-at ISO] [--duplicate-seconds N]
gsda validate FILE
gsda schema [-o FILE]
gsda --version
```

`--generated-at` sets the dataset clock. It does not move the passes. The
checked-in example uses it so the file does not change every time someone
runs the demo.

A bad AWS file, as the CLI prints it:

```bash
uv run gsda convert aws-ground-station fixtures/synthetic/aws-ground-station/missing-start.json
```

```text
aws-ground-station: error: missing_field at contactList[0].startTime [aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa]: contactList[0].startTime is required
```

## Adding a provider

Subclass nothing. Write a class with `name`, `media_type`, `summary`, and
`build`, then add it to `load_adapters()` in
`src/gsda/adapters/registry.py`. The steps, the skeleton, and the rules that
keep the schema reusable are in
[docs/adding-a-provider.md](docs/adding-a-provider.md).

## Example

One failed contact from the merged timeline, abbreviated. The full file has
14 contacts, 7 link samples, and 4 overlaps.

```json
{
  "id": "aws-ground-station:11111111-1111-4111-8111-111111111111",
  "provider": "aws-ground-station",
  "provider_contact_id": "11111111-1111-4111-8111-111111111111",
  "satellite_id": "norad:99901",
  "ground_station_id": "gs:aws-ground-station:ohio-1",
  "status": "failed",
  "commitment": "committed",
  "raw_status": "FAILED",
  "window_kind": "reservation",
  "planned_aos": "2027-01-18T11:41:06Z",
  "planned_los": "2027-01-18T11:49:12Z",
  "max_elevation_deg": 28.4,
  "band": "X",
  "polarization": "RHCP",
  "downlink_frequency_hz": 8212500000.0,
  "downlink_rate_bps": 150000000.0,
  "data_volume_bytes": 0,
  "failure_reason": "Downlink carrier lock not achieved before LOS",
  "failure_category": "rf_lock"
}
```

## Development

```bash
uv sync --locked --all-groups
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

CI runs those four on Python 3.11, 3.12, and 3.13.

## What this is not

- Not a scheduler, a propagator, or a telemetry decoder. It normalizes
  records other tools already exported.
- Not a claim that the KSAT CSV or the CCSDS subset is what those sources
  emit in production. The assumptions are in [docs/providers.md](docs/providers.md).
- Not a cross-network site catalog. Two providers can both mean Svalbard and
  still produce two station records.
- Not a place where unmodeled provider fields are preserved. If a consumer
  needs a field, it has to be added to the model.

## License

MIT. See [LICENSE](LICENSE).
