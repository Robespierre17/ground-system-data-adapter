"""CLI exit codes and the checked-in schema and example."""

from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from tests.conftest import FIXTURES, NOW, ROOT
from typer.testing import CliRunner

from gsda import convert, export_json_schema, load_dataset, merge
from gsda.cli import app
from gsda.models import dump_dataset

runner = CliRunner()
AWS = FIXTURES / "aws-ground-station" / "helios-week.json"
KSAT = FIXTURES / "ksat" / "helios-week.csv"
CCSDS = FIXTURES / "ccsds" / "helios-week.xml"
GENERATED_AT = "2027-01-19T12:00:00Z"


def test_providers_version_and_schema(tmp_path: Path) -> None:
    providers = runner.invoke(app, ["providers"])
    assert providers.exit_code == 0
    assert "aws-ground-station" in providers.stdout
    assert "ccsds-simple-schedule" in providers.stdout
    version = runner.invoke(app, ["--version"])
    assert version.exit_code == 0
    assert version.stdout.strip() == "1.0.0"
    destination = tmp_path / "schema.json"
    schema = runner.invoke(app, ["schema", "-o", str(destination)])
    assert schema.exit_code == 0
    assert json.loads(destination.read_text())["title"] == "CanonicalDataset"


def test_convert_merge_and_validate(tmp_path: Path) -> None:
    aws_out = tmp_path / "aws.json"
    ksat_out = tmp_path / "ksat.json"
    ccsds_out = tmp_path / "ccsds.json"
    timeline = tmp_path / "timeline.json"
    converted = runner.invoke(
        app,
        [
            "convert",
            "aws-ground-station",
            str(AWS),
            "-o",
            str(aws_out),
            "--generated-at",
            GENERATED_AT,
        ],
    )
    assert converted.exit_code == 0, converted.output
    assert (
        runner.invoke(
            app, ["convert", "ksat", str(KSAT), "-o", str(ksat_out), "--generated-at", GENERATED_AT]
        ).exit_code
        == 0
    )
    assert (
        runner.invoke(
            app,
            [
                "convert",
                "ccsds-simple-schedule",
                str(CCSDS),
                "-o",
                str(ccsds_out),
                "--generated-at",
                GENERATED_AT,
            ],
        ).exit_code
        == 0
    )
    merged = runner.invoke(
        app,
        [
            "merge",
            str(aws_out),
            str(ksat_out),
            str(ccsds_out),
            "-o",
            str(timeline),
            "--generated-at",
            GENERATED_AT,
        ],
    )
    assert merged.exit_code == 0, merged.output
    validated = runner.invoke(app, ["validate", str(timeline)])
    assert validated.exit_code == 0, validated.output
    assert "14 contacts" in validated.stdout
    document = json.loads(timeline.read_text())
    jsonschema.Draft202012Validator(
        export_json_schema(),
        format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER,
    ).validate(document)


def test_strict_convert_does_not_write_a_partial_file(tmp_path: Path) -> None:
    destination = tmp_path / "nope.json"
    result = runner.invoke(
        app,
        [
            "convert",
            "aws-ground-station",
            str(FIXTURES / "aws-ground-station" / "missing-start.json"),
            "-o",
            str(destination),
        ],
    )
    assert result.exit_code == 1
    assert "missing_field" in result.output
    assert not destination.exists()


def test_unknown_provider_exits_2() -> None:
    result = runner.invoke(app, ["convert", "leaf-space", str(AWS)])
    assert result.exit_code == 2
    assert "unknown provider" in result.output


def test_lenient_writes_partial_output_and_exits_1(tmp_path: Path) -> None:
    source = tmp_path / "mixed.json"
    source.write_text(
        json.dumps(
            {
                "contactList": [
                    {
                        "contactId": "good",
                        "contactStatus": "COMPLETED",
                        "startTime": "2027-01-18T00:00:00Z",
                        "endTime": "2027-01-18T00:10:00Z",
                        "groundStation": "Ohio 1",
                        "tags": {"spacecraft": "HELIOS-1", "noradId": "99901"},
                    },
                    {"contactId": "bad", "contactStatus": "SCHEDULED", "groundStation": "Ohio 1"},
                ]
            }
        ),
        encoding="utf-8",
    )
    destination = tmp_path / "partial.json"
    result = runner.invoke(
        app, ["convert", "aws-ground-station", str(source), "-o", str(destination), "--lenient"]
    )
    assert result.exit_code == 1
    assert destination.exists()
    loaded = load_dataset(destination)
    assert len(loaded.contacts) == 1


def test_checked_in_schema_and_example_match_the_library() -> None:
    schema_path = ROOT / "schema" / "canonical-dataset-1.0.0.json"
    example_path = ROOT / "examples" / "helios-merged-timeline.json"
    assert json.loads(schema_path.read_text()) == export_json_schema()
    fresh = merge(
        [
            convert("aws-ground-station", AWS, now=NOW),
            convert("ksat", KSAT, now=NOW),
            convert("ccsds-simple-schedule", CCSDS, now=NOW),
        ],
        now=NOW,
    )
    assert load_dataset(example_path).model_dump(mode="json") == fresh.model_dump(mode="json")
    assert dump_dataset(fresh) == example_path.read_text(encoding="utf-8")


def test_validate_rejects_garbage(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    result = runner.invoke(app, ["validate", str(bad)])
    assert result.exit_code == 1
    wrong = tmp_path / "version.json"
    wrong.write_text(json.dumps({"schema_version": "9.9.9"}), encoding="utf-8")
    version = runner.invoke(app, ["validate", str(wrong)])
    assert version.exit_code == 1
    assert "schema_version" in version.output


def test_cli_error_paths(tmp_path: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    merged = runner.invoke(app, ["merge", str(bad)])
    assert merged.exit_code == 1
    schema = runner.invoke(app, ["schema"])
    assert schema.exit_code == 0
    assert "urn:gsda:schema:canonical-dataset:1.0.0" in schema.stdout
    stamped = runner.invoke(
        app,
        ["convert", "aws-ground-station", str(AWS), "--generated-at", "not-a-time"],
    )
    assert stamped.exit_code != 0
    stdout = runner.invoke(
        app,
        ["convert", "ksat", str(KSAT), "--generated-at", GENERATED_AT],
    )
    assert stdout.exit_code == 0
    assert '"schema_version"' in stdout.stdout
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    args = ["convert", "aws-ground-station", str(AWS), "--generated-at", GENERATED_AT]
    assert runner.invoke(app, [*args, "-o", str(first)]).exit_code == 0
    assert runner.invoke(app, [*args, "-o", str(second)]).exit_code == 0
    duplicate = runner.invoke(app, ["merge", str(first), str(second)])
    assert duplicate.exit_code == 1
    assert "duplicate_contact_id" in duplicate.output


@pytest.mark.parametrize("args", [["convert"], ["merge"]])
def test_help_without_arguments(args: list[str]) -> None:
    result = runner.invoke(app, args)
    assert result.exit_code != 0
