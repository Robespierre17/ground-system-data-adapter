# Provider formats

v1 reads three formats. Two of them follow a public specification closely
enough that an engineer can check the mapping. The third is a synthetic portal
export, because that vendor does not publish a booking-file schema. None of
the fixtures are operational data.

| Provider id | Media | What it is | What it is not |
| --- | --- | --- | --- |
| `aws-ground-station` | JSON | Contact objects shaped like AWS Ground Station `ContactData` | A live API client, a boto3 dependency, or a copy of an account export |
| `ksat` | CSV | A documented portal CSV in the style of a polar-network booking export | A Kongsberg Satellite Services API or file format |
| `ccsds-simple-schedule` | XML | A teaching subset that uses CCSDS 902.1-B-1 information-model names | A document that validates against `902x01b1TC1-SmplSchd.xsd` |

Leaf Space and Azure Orbital are not adapters. Leaf Space publishes an API,
but not a field-level schema we can implement without an ICD. Azure Orbital
Ground Station was retired on 18 December 2024; the ARM contact resource is
still a useful reference for planned-versus-actual times, and it is a
reasonable v1.1 adapter for historical exports. See `docs/adding-a-provider.md`.

## AWS Ground Station

Public references:

- [ContactData](https://docs.aws.amazon.com/ground-station/latest/APIReference/API_ContactData.html)
- [ListContacts](https://docs.aws.amazon.com/ground-station/latest/APIReference/API_ListContacts.html)
- [Elevation](https://docs.aws.amazon.com/ground-station/latest/APIReference/API_Elevation.html) (`DEGREE_ANGLE` or `RADIAN`)
- [SpectrumConfig](https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/aws-properties-groundstation-config-spectrumconfig.html) for the frequency object shape used by the extension

The adapter accepts either `{"contactList": [...], "linkSamples": [...]}` or a
bare array of contacts. Unknown top-level keys other than `gsdaFixture` produce
a warning. `gsdaFixture` is a human label and is ignored.

| Source | Canonical | Notes |
| --- | --- | --- |
| `contactId` | `provider_contact_id`, and `id = aws-ground-station:{contactId}` | Not validated as a UUID |
| `contactStatus` | `status`, `commitment`, `raw_status` | Case-insensitive. See the table below |
| `startTime`, `endTime` | `planned_aos`, `planned_los` | `window_kind = reservation`. Not copied to `actual_aos` |
| `maximumElevation` | `max_elevation_deg` | Degrees or radians |
| `visibilityStartTime`, `visibilityEndTime` | `visibility_start`, `visibility_end` | Mask crossing, when present |
| `prePassStartTime`, `postPassEndTime` | `setup_start`, `teardown_end` | Antenna setup and teardown |
| `groundStation`, `region` | station `name`, `region` | Region is copied, not checked against a station catalog |
| `tags.spacecraft` or `tags.satelliteName` | satellite `name` | Tags are free-form in the real API. This key choice is an operator convention |
| `tags.noradId`, `tags.cosparId`, `tags.operator`, `tags.orbitRegime` | satellite fields | Same convention. Absent tags stay null |
| `satelliteArn` | satellite name fallback | Resource suffix, only when no name tag is present |
| `errorMessage` | `failure_reason` | Category is a keyword heuristic |
| `downlinkSummary` | band, polarization, frequency, rate, bytes, frames | **Extension.** ContactData does not carry these |
| `linkSamples` | `link_events` | **Extension.** Not a CloudWatch export |

`downlinkSummary.centerFrequency` and `downlinkRate` use `{value, units}`.
`bytesReceived` may be an integer byte count or `{value, units}`.

Timestamps may be ISO-8601 or Unix time. Numeric values in `[1e9, 1e11)` are
seconds; values in `[1e12, 1e14)` are milliseconds. That covers 2001–5138
without the two ranges overlapping.

| `contactStatus` | `status` | `commitment` |
| --- | --- | --- |
| `AVAILABLE` | `available` | `none` |
| `SCHEDULING` | `scheduled` | `tentative` |
| `SCHEDULED` | `scheduled` | `committed` |
| `CANCELLED`, `CANCELLING`, `AWS_CANCELLED` | `cancelled` | `none` |
| `PREPASS`, `PASS`, `POSTPASS` | `in_progress` | `committed` |
| `COMPLETED` | `completed` | `committed` |
| `FAILED`, `AWS_FAILED` | `failed` | `committed` |
| `FAILED_TO_SCHEDULE` | `failed_to_schedule` | `none` |
| anything else | `unknown` | `none`, plus a warning |

An unrecognized status does not drop the contact. The original token stays in
`raw_status`.

Account `123456789012` in the fixture ARNs is the account number AWS uses in
its own documentation examples.

## KSAT-style CSV

There is no public KSAT booking schema to implement. This CSV is the contract.
Station codes (`SVALSAT`, `TROLL`, `PUQ`, `SNG`) are mnemonic labels in the
fixture, not an official code list. Coordinates in the fixture are rounded
public-site figures so the file is readable; they are not surveyed antenna
positions and must not be used for pointing.

A line whose first non-whitespace character is `#` is a disclaimer, not a header.

Required columns: `pass_id`, `spacecraft_name`, `aos`, `los`, `booking_status`,
and at least one of `station_name` or `station_code`.

| Column | Unit | Canonical |
| --- | --- | --- |
| `aos`, `los` | timestamp | `planned_aos`, `planned_los` (`window_kind = scheduled_aos`) |
| `actual_aos`, `actual_los` | timestamp | `actual_aos`, `actual_los` |
| `time_zone` | IANA name, or `UTC` | Applied only when the timestamp is naive |
| `max_elevation_deg`, azimuth columns | degrees | degrees, azimuth wrapped into `[0, 360)` |
| `downlink_mhz`, `uplink_mhz` | megahertz | hertz |
| `data_volume`, `data_volume_unit` | see below | `data_volume_bytes` |
| `downlink_rate`, `downlink_rate_unit` | see below | `downlink_rate_bps` |
| `norad_id`, `cospar_id`, `operator`, `orbit_regime` | | satellite fields |
| `latitude_deg`, `longitude_deg`, `altitude_m` | deg, deg, m | station location |
| `orbit` | integer | `orbit_number` |
| `failure_reason` | text | `failure_reason` plus a keyword category |

Volume units: `B`, `MB`, `MiB`, `Mbit`, and the other prefixes documented in
the README. `Mb` is rejected. Rate units: `Mbps` is bits per second; `MBps`
is bytes per second converted with ×8.

If a timestamp already has `Z` or an offset, `time_zone` is not applied. A
disagreement is a warning (`timezone_ignored`), and the offset on the
timestamp wins. The Svalbard row in the fixture is naive `03:14` with
`Europe/Oslo`, which is `02:14Z` in January. That is the same window as the
CCSDS day-of-year track, and merge reports the pair as one pass seen twice.

| `booking_status` | `result` | `status` | `commitment` |
| --- | --- | --- | --- |
| `REJECTED` | any | `failed_to_schedule` | `none` |
| `CANCELLED` | any, or result `CANCELLED` | `cancelled` | `none` |
| any | `SUCCESS` | `completed` | `committed` |
| any | `PARTIAL` | `partial` | `committed` |
| any | `FAILED` or `NO_LOCK` | `failed` | `committed` |
| `CONFIRMED` | empty | `scheduled` | `committed` |
| `REQUESTED` | empty | `scheduled` | `tentative` |
| anything else | | `unknown` | `none`, plus a warning |

`raw_status` is `CONFIRMED/SUCCESS` when a result is present, otherwise
`CONFIRMED`.

## CCSDS simple schedule

Reference: CCSDS 902.1-B-1, *Cross Support Service Management — Simple Schedule
Format Specification* ([PDF](https://ccsds.org/Pubs/902x1b1c1.pdf)). The
normative schema is `902x01b1TC1-SmplSchd.xsd` in the SANA registry. This
adapter does not claim conformance.

What it does take from the standard:

- A schedule is a list of `ScheduledPackage` elements, each with a `user`
  (normally a spacecraft) and one or more `ScheduledActivity` elements.
- `beginningOfTrack` / `endOfTrack` are the track window, in CCSDS ASCII time
  code A or B. They are not AOS. `window_kind = beginning_of_track`.
- `activityStatus` `COMMITTED` or `TENTATIVE` is a commitment, not an
  execution result. `actual_aos` stays null.
- `user` of `UNALLOCATED` or `PROVIDER-CSSS` is not a spacecraft. The activity
  is kept as a `station_outage`, and a contact on that aperture during the
  window is an `outage_collision`.
- `apertureRef`, `orbitNumber`, and `serviceType` keep their standard meanings.
  `serviceType` is stored as the source token, not translated into a band.

What it deliberately does not do:

- Validate against the XSD, including the normative namespace.
- Apply `OVERLAP_INCLUSION` or `START_INCLUSION`. Packages in the file are imported.
- Represent service-package association (`ScheduledPkgAssn`).

GSDA extensions, ignored when absent, so a file can stay close to the
information model:

| Element | Where | Canonical |
| --- | --- | --- |
| `noradId`, `cosparId`, `operator`, `orbitRegime` | package | satellite |
| `stationName` | activity | station name; `apertureRef` stays the site code |
| `band`, `polarization`, `downlinkFrequencyMHz`, `uplinkFrequencyMHz` | activity | RF fields |

The week fixture uses the identity extensions and does not invent RF fields.
A planning product should not grow a measured downlink just because it was parsed.

Identifiers may be attributes (`scheduledPackageId`, `scheduledActivityId`) or
child elements. The canonical contact id is
`ccsds-simple-schedule:{packageId}/{activityId}`.

If the header has a usable `startTime` and `endTime`, an activity outside that
window is imported and tagged `outside_schedule_window`. A broken header time
is a warning; it does not reject the packages.

| `activityStatus` | `status` | `commitment` |
| --- | --- | --- |
| `COMMITTED` | `scheduled` | `committed` |
| `TENTATIVE` | `scheduled` | `tentative` |
| `AVAILABLE` | `available` | `none` |
| `UNAVAILABLE` | `cancelled` | `none` |
| anything else | `unknown` | `none`, plus a warning |
