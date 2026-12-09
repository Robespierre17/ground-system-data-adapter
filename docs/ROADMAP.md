# Roadmap

Schema 1.0.0 is the contract for the three consumers below. They should read
`CanonicalDataset` and not grow their own pass parsers. A breaking change to
the model bumps `schema_version` and the package major version together.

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

`possible_duplicate` is not two passes. A scheduler that ignores it will
double-book a spacecraft that was published once as a CCSDS schedule and
again as a portal CSV. The default match is 60 seconds on both endpoints
(`--duplicate-seconds`).

This library does not model onboard recorder state, priority, or a minimum
elevation mask as a constraint separate from the windows the provider already
filtered. Those belong to the scheduler. A mask failure that the provider
already rejected shows up as `failed_to_schedule` with category `mask`.

## Lunar rover power simulator

A contact is a comms opportunity: the radio is on from `planned_aos` to
`planned_los`, and the energy cost is the simulator's function of duration
and band. `downlink_rate_bps` times the duration is a capacity estimate.
`data_volume_bytes` is volume already moved, when the source reported it.

`orbit_regime = lunar` is available for a source that says the vehicle is
lunar. v1 does not infer it, and the Helios fixtures are SSO. There is no
rover pose, no solar aspect angle, and no DTE/DTN delay. Those are simulator
state. If a rover is not a NORAD object, identify it with `name:{normalized}`
until a later schema adds a `vehicle` distinct from `Satellite`.

`window_kind` matters here. A CCSDS `beginning_of_track` is not the instant
the radio must be on, and an AWS `reservation` includes whatever the contact
window included. The simulator should not treat every window as geometric AOS.

## After v1

- A cross-network site catalog, so Svalbard from two providers can be one
  aperture when an operator says they are. v1 refuses to guess.
- Azure Orbital historical exports, using the published 2022-11-01 contact
  resource (`reservationStartTime` versus `rxStartTime`). The service itself
  was retired in December 2024.
- A Leaf Space adapter once an ICD or the public API schema is available to
  implement field for field. v1 does not invent one.
- Conformance against `902x01b1TC1-SmplSchd.xsd` for the CCSDS adapter, or a
  second adapter that only accepts valid schedules.
- Optional retention of the source record for audit. v1 drops unmodeled
  fields so the canonical file stays the contract.
