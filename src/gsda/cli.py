"""Command-line interface for converting and merging ground-station schedules."""

from __future__ import annotations

import json
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from typing import NoReturn

import typer

from gsda.errors import ConversionError, GsdaError, SchemaVersionError, UnknownProviderError
from gsda.models import (
    CanonicalDataset,
    IssueSeverity,
    dump_dataset,
    export_json_schema,
    format_issues,
)
from gsda.service import convert, list_providers, load_dataset, merge
from gsda.summary import summarize
from gsda.timeline import render_timeline
from gsda.timeutil import TimeError, parse_timestamp

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help="Normalize ground-station contact schedules into one canonical dataset.",
)


def _version(value: bool) -> None:
    if value:
        typer.echo(version("gsda"))
        raise typer.Exit()


@app.callback()
def main(
    version_flag: bool = typer.Option(
        False,
        "--version",
        callback=_version,
        is_eager=True,
        help="Print the package version and exit.",
    ),
) -> None:
    """Normalize ground-station contact schedules into one canonical dataset."""


@app.command("providers")
def providers_command() -> None:
    """List the provider formats this release can read."""
    for info in list_providers():
        typer.echo(f"{info.name}\t{info.media_type}")
        typer.echo(f"    {info.summary}")


@app.command("convert")
def convert_command(
    provider: str = typer.Argument(..., help="Provider id from `gsda providers`."),
    source: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write JSON here instead of stdout."
    ),
    lenient: bool = typer.Option(
        False,
        "--lenient",
        help="Keep records that parsed. Per-record errors stay in the file and the exit code is 1.",
    ),
    generated_at: str | None = typer.Option(
        None,
        "--generated-at",
        help="UTC timestamp to store as generated_at. Default is the current time.",
    ),
    duplicate_ratio: float = typer.Option(
        0.8,
        "--duplicate-ratio",
        min=0.01,
        max=1.0,
        help="Minimum shared fraction of the shorter window for two providers to be one pass.",
    ),
) -> None:
    """Convert one provider file to the canonical dataset."""
    try:
        dataset = convert(
            provider,
            source,
            lenient=lenient,
            now=_parse_generated_at(generated_at),
            duplicate_ratio=duplicate_ratio,
        )
    except UnknownProviderError as exc:
        _fail(exc, 2)
    except (ConversionError, GsdaError) as exc:
        _fail(exc, 1)
    _write(dataset, output)
    if _has_errors(dataset):
        raise typer.Exit(1)


@app.command("merge")
def merge_command(
    sources: list[Path] = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the timeline here instead of stdout."
    ),
    generated_at: str | None = typer.Option(
        None, "--generated-at", help="UTC timestamp to store as generated_at."
    ),
    duplicate_ratio: float = typer.Option(0.8, "--duplicate-ratio", min=0.01, max=1.0),
) -> None:
    """Merge canonical JSON files into one timeline, recomputing overlaps."""
    loaded = []
    for source in sources:
        try:
            loaded.append(load_dataset(source))
        except (SchemaVersionError, GsdaError) as exc:
            _fail(exc, 1)
    try:
        dataset = merge(
            loaded,
            now=_parse_generated_at(generated_at),
            duplicate_ratio=duplicate_ratio,
        )
    except ConversionError as exc:
        _fail(exc, 1)
    _write(dataset, output)
    for line in summarize(dataset):
        typer.echo(line)
    if _has_errors(dataset):
        raise typer.Exit(1)


@app.command("summary")
def summary_command(
    source: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
) -> None:
    """Print the short operator summary for a canonical JSON file."""
    try:
        dataset = load_dataset(source)
    except GsdaError as exc:
        _fail(exc, 1)
    for line in summarize(dataset):
        typer.echo(line)


@app.command("timeline")
def timeline_command(
    source: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
    html: Path = typer.Option(..., "--html", help="Write a self-contained HTML page here."),
) -> None:
    """Write a static timeline page. Stations are rows and passes are bars."""
    try:
        dataset = load_dataset(source)
    except GsdaError as exc:
        _fail(exc, 1)
    html.parent.mkdir(parents=True, exist_ok=True)
    html.write_text(render_timeline(dataset), encoding="utf-8")
    typer.echo(f"wrote {html}")


@app.command("validate")
def validate_command(
    source: Path = typer.Argument(..., exists=True, dir_okay=False, readable=True),
) -> None:
    """Check that a JSON file is a canonical dataset this release can read."""
    try:
        dataset = load_dataset(source)
    except GsdaError as exc:
        _fail(exc, 1)
    errors = [issue for issue in dataset.issues if issue.severity is IssueSeverity.ERROR]
    warnings = len(dataset.issues) - len(errors)
    typer.echo(
        f"valid {dataset.schema_version} {dataset.kind}: "
        f"{len(dataset.contacts)} contacts, {len(dataset.link_events)} link events, "
        f"{len(dataset.overlaps)} overlaps, {len(errors)} errors, {warnings} warnings"
    )
    if dataset.issues:
        typer.echo(format_issues(dataset.issues), err=True)
    if errors:
        raise typer.Exit(1)


@app.command("schema")
def schema_command(
    output: Path | None = typer.Option(
        None, "--output", "-o", help="Write the JSON Schema here instead of stdout."
    ),
) -> None:
    """Print the canonical dataset JSON Schema."""
    text = json.dumps(export_json_schema(), indent=2) + "\n"
    if output is None:
        typer.echo(text, nl=False)
        return
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8")


def _parse_generated_at(value: str | None) -> datetime | None:
    if value is None:
        return None
    try:
        return parse_timestamp(value)
    except TimeError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _write(dataset: CanonicalDataset, output: Path | None) -> None:
    text = dump_dataset(dataset)
    if output is None:
        typer.echo(text, nl=False)
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
    if dataset.issues:
        typer.echo(format_issues(dataset.issues), err=True)


def _has_errors(dataset: CanonicalDataset) -> bool:
    return any(issue.severity is IssueSeverity.ERROR for issue in dataset.issues)


def _fail(exc: GsdaError, code: int) -> NoReturn:
    typer.echo(str(exc), err=True)
    raise typer.Exit(code)
