# Synthetic fixtures

Every file in this directory is invented. `helios-week.*` is a 7-day propagation
of two fictional sun-synchronous satellites, written by
`scripts/generate_helios_week.py`. NORAD 99901 and 99902 are not real catalog
numbers. Do not use any of this for pointing or operations.

The shapes are documented in `docs/providers.md`:

* `aws-ground-station/` follows the public AWS Ground Station `ContactData`
  fields, plus clearly named operator extensions (`downlinkSummary`,
  `linkSamples`). It is not an AWS API response.
* `ksat/` is a portal CSV this project defined. It is not a Kongsberg
  Satellite Services format.
* `ccsds/` uses names from CCSDS 902.1-B-1 and a private namespace. It will
  not validate against the normative Simple Schedule XSD.

Station coordinates are rounded public-site figures for the story, not
surveyed antenna positions.
