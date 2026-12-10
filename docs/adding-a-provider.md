# Adding a provider

A provider is one class and one line in the registry. The registry is
explicit on purpose: `src/gsda/adapters/registry.py` lists every format this
release accepts, and there is no entry-point scan to discover plugins.

## 1. Write the adapter

Create `src/gsda/adapters/<name>.py`. The class needs `name`, `media_type`,
`summary`, and `build`. `build` receives bytes and returns a
`CanonicalDataset`. Record every problem on the `Builder` and add a contact
only when that record produced no error-severity issues.

```python
from datetime import datetime, timedelta

from gsda.assemble import Builder
from gsda.models import CanonicalDataset


class ExampleAdapter:
    name = "example"
    media_type = "application/json"
    summary = "One sentence a `gsda providers` user can read."

    def build(
        self,
        data: bytes,
        *,
        source_name: str | None,
        now: datetime,
        duplicate_tolerance: timedelta,
    ) -> CanonicalDataset:
        builder = Builder(
            provider=self.name,
            source_name=source_name,
            media_type=self.media_type,
            now=now,
            note="What this adapter assumes, in one or two sentences.",
            duplicate_tolerance=duplicate_tolerance,
        )
        # Parse into locals. builder.error(...) for bad fields.
        # builder.add_satellite / add_station / add_contact only if the record is clean.
        return builder.finish()
```

Use `gsda.fields` for timestamps, units, bands, and catalog ids so the error
codes stay stable. Map the provider's window onto `planned_aos` /
`planned_los` and set `window_kind` to the honest description. Copy a measured
AOS into `actual_aos` only when the source has a separate field.

Put the provider's own status string in `raw_status`. Pick the canonical
`status` and `commitment` from the tables in `docs/providers.md` rather than
inventing a new state. An unrecognized status should warn and store
`unknown`, not drop the pass.

## 2. Register it

Add the class to the list in `load_adapters()` in
`src/gsda/adapters/registry.py`. The test
`tests/test_cli.py::test_providers_version_and_schema` checks that `gsda
providers` prints the id.

## 3. Fixture, mapping, test

- Add a synthetic file under `fixtures/synthetic/<name>/` whose first lines
  say it is synthetic and what it is modeled on.
- Document the field mapping and the assumptions in `docs/providers.md`.
  If you had to guess, say so in the same paragraph as the mapping.
- Add a test that converts the fixture and checks the canonical fields that
  would embarrass you if they were wrong: UTC, units, status, and whether
  actuals were invented.

## Rules that keep the dataset reusable

- Canonical ids are `norad:{id}` or `name:{normalized}` for spacecraft, and
  `gs:{provider}:{site}[:{antenna}]` for apertures. Do not join two networks'
  stations because the names look similar.
- Do not keep a raw blob of the provider record in v1. If a consumer needs a
  field, add it to the model and to the JSON Schema.
- A new required field on `Contact` is a schema break (`schema_version`
  2.0.0). An optional field with a default of null is 1.1.0.
- Structural failures (`parse_error`, `missing_column`) must still be errors
  when the caller passes `lenient=True`. Lenient mode only skips bad records.
