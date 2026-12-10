# Roadmap

Schema 1.1.0 is the contract. Consumers should read `CanonicalDataset` and
not grow their own pass parsers. A breaking change bumps `schema_version`.

## Incident replay timeline

The replay tool walks one spacecraft through a bad day.

It should sort `contacts` and `link_events` by time, keep passes whose
`status` is `failed` or `partial`, and group them by `failure_category`.
`eb_n0_db`, `rssi_dbm`, and `carrier_locked` are the series to plot against
`elevation_deg`. `failure_reason` is the text to show a human; the category
is only a filter.

`possible_duplicate` overlaps are the same pass reported by two networks.
The timeline should draw one pass and hang both reports off it, including a
`duplicate_status_disagreement` when the plan says tentative and the portal
says rejected. `raw_status` is what each network actually said.

v1 does not synthesize carrier-lock events from a boolean. If a network emits
an explicit lock transition, it arrives as `kind = carrier_lock`. The replay
tool should not assume every sample stream has those transitions.

## Fleet downlink scheduler

The scheduler consumes windows. It does not ask this library to choose one.

Useful inputs:

- `status` of `scheduled` or `available`, plus `commitment`
- `planned_aos`, `planned_los`, `band`, `downlink_rate_bps`
- `max_elevation_deg` and the station id
- `overlaps` of kind `same_spacecraft`

`available` is an opportunity (AWS `AVAILABLE`), not a booking. It does not
produce a `same_spacecraft` overlap. `cancelled` and `failed_to_schedule` do
not either: the aperture was not used. `failed` still overlaps, because the
pass was attempted.

`possible_duplicate` is not two passes. Reports that share a `pass_group_id`
are one physical pass: different providers, the same site, and at least 80%
of the shorter window in common (`--duplicate-ratio`). A 30-90 second offset
between beginning-of-track and AOS still matches. `station_conflict` is two
spacecraft on one antenna. `outage_collision` is a pass during maintenance.

This library does not model onboard recorder state, priority, or a minimum
elevation mask as a constraint separate from the windows the provider already
filtered. Those belong to the scheduler. A mask failure that the provider
already rejected shows up as `failed_to_schedule` with category `mask`.

## After v1

- The duplicate matcher uses `fixtures/sites.json` (aliases, then 5 km).
  Station records are still not merged across networks.
- Azure Orbital historical exports, using the published 2022-11-01 contact
  resource (`reservationStartTime` versus `rxStartTime`). The service itself
  was retired in December 2024.
- A Leaf Space adapter once an ICD or the public API schema is available to
  implement field for field. v1 does not invent one.
- Conformance against `902x01b1TC1-SmplSchd.xsd` for the CCSDS adapter, or a
  second adapter that only accepts valid schedules.
- Optional retention of the source record for audit. v1 drops unmodeled
  fields so the canonical file stays the contract.
