"""aethis decide — quick eligibility check."""

from __future__ import annotations

import json
from typing import Optional

import typer
from rich.markup import escape

from aethis_cli import contract
from aethis_cli._terminal_safe import markup_safe, safe_text
from aethis_cli.commands._id_utils import require_ruleset_id
from aethis_cli.commands._input_values import InputFileError, load_input_file
from aethis_cli.config import load_client_or_anon, recorded_ruleset_id
from aethis_cli.decision_view import print_blocking_errors, print_identity, print_sources
from aethis_cli.errors import AethisAPIError
from aethis_cli.output import console, error_panel
from aethis_cli.render import emit, is_json_requested


def decide(
    input_json: str = typer.Option(
        ..., "--input", "-i", help="Field values: a JSON object, or @path.json to read one from a file"
    ),
    ruleset_id: Optional[str] = typer.Option(
        None,
        "--ruleset-id",
        "-b",
        help=(
            "Ruleset ID (the 'Ruleset' column from `aethis projects list`, "
            "e.g. example_ruleset:20260408-abc1234). Not the `proj_*` Project ID. "
            "Defaults to .aethis/state.json if omitted."
        ),
    ),
    explain: bool = typer.Option(False, "--explain", "-e", help="Show reasoning for the decision"),
    include_graph_overlay: bool = typer.Option(
        False,
        "--include-graph-overlay",
        help=(
            "Stamp this decision's per-criterion status onto the rule-map graph "
            "(adds a `graph_overlay` field to the response — see `aethis rulesets graph`)."
        ),
    ),
) -> None:
    """Evaluate eligibility against a published ruleset. No API key required.

    Evaluation is open to everyone: `decide`, `fields` and `explain` call
    public endpoints and work with no account and no key. Authoring rulesets
    (`generate`, `test`, `publish`) is invite-only -- see `aethis login --help`.

    Exit codes:

        0   a decision was reached (eligible, not_eligible or undetermined)
        1   the call failed (unreachable API, auth, or an error envelope)
        3   one or more inputs were rejected, so no decision exists

    Examples:

        aethis decide -b aethis/spacecraft-crew-certification -i '{"space.crew.age": 34, "space.crew.flight_hours": 900}'
        aethis decide -b my_ruleset:20260401-a1b2c3d -i '{"age": 21, "country": "UK"}'
        aethis decide -b my_ruleset:20260401-a1b2c3d --input @inputs.json --explain
        aethis --output json decide -b aethis/spacecraft-crew-certification -i '{...}' --include-graph-overlay
        aethis decide -i '{...}'         # uses ruleset from .aethis/state.json

    Input is a JSON object mapping field IDs to values, inline or as @path to a
    .json, .yaml or .yml file. Use `aethis fields -b <ruleset>`
    to see which fields are available. Use --explain to see the reasoning trace.
    """
    cfg, client = load_client_or_anon()

    if not ruleset_id:
        ruleset_id = recorded_ruleset_id(cfg.config_path)
        if not ruleset_id:
            console.print(
                "[red]No ruleset_id.[/red] Pass --ruleset-id or run from a project "
                "directory where `aethis generate`/`publish` has been run."
            )
            raise typer.Exit(code=1)

    require_ruleset_id(ruleset_id)

    try:
        field_values = load_input_file(input_json) if input_json.startswith("@") else json.loads(input_json)
    except InputFileError as e:
        console.print(f"[red]{escape(safe_text(str(e)))}[/red]")
        raise typer.Exit(code=1)
    except json.JSONDecodeError as e:
        console.print(f"[red]Invalid JSON: {e}[/red]")
        raise typer.Exit(code=1)

    if not isinstance(field_values, dict):
        console.print("[red]Input must be a JSON object, not a list or scalar.[/red]")
        raise typer.Exit(code=1)

    opts = {}
    if explain:
        opts["include_trace"] = True
        opts["include_explanation"] = True
    if include_graph_overlay:
        opts["include_graph_overlay"] = True

    try:
        result = client.decide(ruleset_id, field_values, **opts)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    blocked = contract.is_blocked(result)
    # Every renderer below reads the *guarded* response, not the raw one, so
    # human and machine output cannot diverge: whatever the guard scrubs (a
    # terminal verdict, a satisfying path) is gone before anything is printed.
    result = contract.guard_response(result)

    if is_json_requested():
        emit(result)
        if blocked:
            raise typer.Exit(code=contract.EXIT_BLOCKING_INPUT)
        return

    if include_graph_overlay and result.get("graph_overlay"):
        console.print("[dim]Graph overlay included in the response — rerun with --output json to inspect it.[/dim]")

    # --- Result ---------------------------------------------------------
    if blocked:
        print_blocking_errors(result)
    else:
        decision = contract.presented_decision(result)
        color = {"eligible": "green", "not_eligible": "red"}.get(decision, "yellow")
        console.print("\n[bold]Result[/bold]")
        console.print(f"  Decision: [bold {color}]{markup_safe(decision)}[/bold {color}]")
        console.print(
            f"  Fields:   {markup_safe(result.get('fields_provided'))}/"
            f"{markup_safe(result.get('fields_evaluated'))} provided"
        )
        if result.get("missing_fields"):
            console.print(f"  Missing:  {markup_safe(', '.join(result['missing_fields']))}")

        nq = result.get("next_question")
        if nq:
            console.print(
                f"  Next question: [bold]{markup_safe(nq['question'])}[/bold]  "
                f"({markup_safe(nq['field_id'])}, weight={markup_safe(nq['weight'])})"
            )
        path = result.get("optimal_path")
        if path:
            console.print(f"  Remaining:     {len(path)} questions (total weight={sum(q['weight'] for q in path)})")

    print_identity(result)

    # --- Logic trace ----------------------------------------------------
    if explain and result.get("trace"):
        _print_trace(result["trace"], blocked=blocked)
    if explain and result.get("explanation"):
        _print_explanation(result["explanation"], blocked=blocked)

    # --- Sources --------------------------------------------------------
    if explain:
        print_sources(
            contract.iter_explanation_sources(result.get("explanation")),
            empty_note=(
                "No published source references for the criteria in this "
                "explanation. Citations are attached when a ruleset is "
                "published under the source-reference contract."
            ),
            base_url=getattr(client, "base_url", None),
        )

    if blocked:
        raise typer.Exit(code=contract.EXIT_BLOCKING_INPUT)


_STATUS_ICONS = {
    "satisfied": "[green]PASS[/green]",
    "not_satisfied": "[red]FAIL[/red]",
    "pending": "[yellow]PENDING[/yellow]",
}
# Map API response values to display labels
_API_STATUS_MAP = {"SAT": "satisfied", "UNSAT": "not_satisfied", "UNKNOWN": "pending"}


def _print_trace(trace: dict, *, blocked: bool = False) -> None:
    """Print per-group and per-requirement evaluation results.

    ``blocked`` suppresses every "satisfied by" claim. The guard already
    strips ``trace.path`` (engine parity), but ``satisfied_requirement`` is a
    per-criterion fact the engine deliberately leaves in place — printing it
    as "Satisfied by: X" beside a blocked result would read as the verdict the
    block exists to withhold. Presentation-level suppression, so the payload
    still matches the engine's contract byte for byte.
    """
    console.print("\n[bold]Logic trace — engine path[/bold]")

    if trace.get("path") and not blocked:
        console.print(f"  Satisfied by: [green]{markup_safe(trace['path'])}[/green]")

    groups = trace.get("group_statuses")
    if groups:
        for group, status in groups.items():
            mapped = _API_STATUS_MAP.get(status, status)
            icon = _STATUS_ICONS.get(mapped, f"[yellow]{markup_safe(mapped)}[/yellow]")
            console.print(f"  {icon}  {markup_safe(group)}")

    reqs = trace.get("requirements")
    if isinstance(reqs, list):
        for req in reqs:
            status = req.get("status", "")
            title = req.get("title") or req.get("id", "")
            icon = {"satisfied": "[green]\u2713[/green]", "not_satisfied": "[red]\u2717[/red]"}.get(
                status, "[yellow]?[/yellow]"
            )
            console.print(f"  {icon} {markup_safe(title)}")
            if req.get("reason"):
                console.print(f"    {markup_safe(req['reason'])}")
    elif isinstance(reqs, dict):
        for req_id, info in reqs.items():
            if isinstance(info, dict):
                status = info.get("status", "")
                icon = {"satisfied": "[green]\u2713[/green]", "not_satisfied": "[red]\u2717[/red]"}.get(
                    status, "[yellow]?[/yellow]"
                )
                console.print(f"  {icon} {markup_safe(req_id)}")
                if info.get("reason"):
                    console.print(f"    {markup_safe(info['reason'])}")
            else:
                console.print(f"  {markup_safe(req_id)}: {markup_safe(info)}")

    if trace.get("satisfied_requirement") and not blocked:
        console.print(f"\n  Satisfied by: [green]{markup_safe(trace['satisfied_requirement'])}[/green]")

    if trace.get("failing_requirements"):
        console.print("\n  Failing:")
        for fr in trace["failing_requirements"]:
            if isinstance(fr, dict):
                console.print(f"    [red]\u2717[/red] {markup_safe(fr.get('title', fr.get('id', '')))}")
            else:
                console.print(f"    [red]\u2717[/red] {markup_safe(fr)}")


_CRITERION_ICONS = {
    "satisfied": "[green]✓[/green]",
    "not_satisfied": "[red]✗[/red]",
    "pending": "[yellow]?[/yellow]",
}


def _print_explanation(explanation: dict, *, blocked: bool = False) -> None:
    """Print the layered decision explanation.

    Shape (see aethis-core public decide route): `{decision, decision_path?,
    groups: [{group, status, criteria: [{criterion_id, title, status,
    supporting_facts?, source_refs?}]}], unused_facts}`.
    """
    console.print("\n[bold]Logic trace — criteria[/bold]")
    console.print(
        "  [dim]Per-criterion evaluation. Explanatory only — the Result block "
        "above is the outcome; criterion statuses never aggregate into one.[/dim]"
    )

    path = explanation.get("decision_path")
    if path and not blocked:
        console.print(f"  Satisfied by: [green]{markup_safe(path)}[/green]")

    for group in explanation.get("groups", []) or []:
        name = group.get("group", "")
        status = group.get("status", "")
        icon = _STATUS_ICONS.get(status, f"[yellow]{markup_safe(status)}[/yellow]")
        console.print(f"\n  [bold]{markup_safe(name)}[/bold] {icon}")

        for crit in group.get("criteria", []) or []:
            cstatus = crit.get("status", "")
            cicon = _CRITERION_ICONS.get(cstatus, "[yellow]?[/yellow]")
            title = crit.get("title") or crit.get("criterion_id", "")
            cid = crit.get("criterion_id", "")
            suffix = f" [dim]({markup_safe(cid)})[/dim]" if cid and cid != title else ""
            console.print(f"    {cicon} {markup_safe(title)}{suffix}")
            for fact in crit.get("supporting_facts", []) or []:
                if isinstance(fact, dict):
                    console.print(
                        f"        [dim]{markup_safe(fact.get('field', ''))} = {markup_safe(fact.get('value', ''))}[/dim]"
                    )

    unused = explanation.get("unused_facts") or []
    if unused:
        console.print("\n  [dim]Unused fields (provided but not referenced by any satisfied criterion):[/dim]")
        for field in unused:
            console.print(f"    [dim]- {markup_safe(field)}[/dim]")
