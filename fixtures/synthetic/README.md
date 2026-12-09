# Synthetic fixtures

Every file in this directory is **invented**. The spacecraft (Helios Imaging,
NORAD 99901 and 99902), contacts, angles, and volumes are not from a real
mission and are not safe to use for pointing or operations.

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
