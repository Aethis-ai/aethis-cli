"""aethis rulesets — list, create, show, promote, archive rulesets.

In the converged 2-term authoring model (`docs/RULEBOOK_AUTHORING_MODEL.md`
in the workspace), a Ruleset is the named, versioned part of a Rulebook.
The lifecycle commands added in Phase B.1b — ``create``, ``show``,
``promote-to-live`` — scope to a rulebook explicitly (positional first
argument). The legacy ``-p <project_id>`` and ``--public`` modes of
``list`` are preserved while the project-scoped authoring pipeline is
retired in a future phase.
"""

from __future__ import annotations

from typing import Optional

import typer
from rich.table import Table

from aethis_cli._terminal_safe import markup_safe
from aethis_cli.client import make_anonymous_client
from aethis_cli.commands._id_utils import classify_id, require_ruleset_id
from aethis_cli.config import load_client_or_anon, load_client_or_fallback, resolve_base_url_with_source
from aethis_cli.errors import AethisAPIError
from aethis_cli.output import console, error_panel, success, warn
from aethis_cli.prompts import confirm_or_abort
from aethis_cli.render import EMPTY_CELL, Col, emit, identifier_table, is_json_requested
from aethis_cli.source_safeguards import render_source_safeguards

rulesets_app = typer.Typer(
    name="rulesets",
    help="List, create, show, promote, archive rulesets and set their visibility.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)


def _build_public_table(rulesets: list[dict]) -> Table:
    columns = [
        # A ruleset with no slug is addressed by its id, so the first column
        # always holds something `-b` accepts, whichever columns are hidden.
        Col("Slug or ID", identifier=True, style="cyan"),
        Col("Ruleset ID", identifier=True, style="dim", drop=5),
        Col("Name", drop=1),
        Col("Description", drop=4),
        Col("Fields", justify="right", drop=2),
        Col("Rules", justify="right", drop=3),
    ]
    rows = [
        [
            r.get("slug") or r.get("ruleset_id", ""),
            r.get("ruleset_id", ""),
            r.get("name") or EMPTY_CELL,
            r.get("description", "") or EMPTY_CELL,
            str(r.get("field_count", 0)),
            str(r.get("rule_count", 0)),
        ]
        for r in rulesets
    ]
    return identifier_table("Public showcase rulesets", columns, rows)


def _list_public(limit: int, offset: int) -> None:
    """Hit the anonymous catalogue endpoint and render the result."""
    base_url, _ = resolve_base_url_with_source()
    with make_anonymous_client(base_url) as client:
        try:
            rulesets = client.list_public_rulesets(limit=limit, offset=offset)
        except AethisAPIError as e:
            error_panel(e)
            raise typer.Exit(code=1)

    if not rulesets:
        if is_json_requested():
            emit([])
        else:
            console.print("[dim]No public rulesets published yet.[/dim]")
        return

    emit(rulesets, table=lambda: _build_public_table(rulesets))
    if not is_json_requested():
        console.print(
            "\n[dim]Try: aethis fields -b <slug>  ·  aethis explain -b <slug>  ·  aethis decide -b <slug> -i '{...}'[/dim]"
        )


@rulesets_app.command(name="list")
def list_rulesets(
    rulebook: Optional[str] = typer.Argument(
        None,
        help=("Rulebook ID or slug to list rulesets for. When given, takes precedence over --project-id and --public."),
    ),
    project_id: Optional[str] = typer.Option(None, "--project-id", "-p", help="Legacy: list rulesets for a project."),
    status: Optional[str] = typer.Option(
        None, "--status", "-s", help="Filter by status (comma-separated; project mode only)."
    ),
    public: bool = typer.Option(
        False,
        "--public",
        help="List the cross-tenant public showcase catalogue (no auth required).",
    ),
    limit: int = typer.Option(20, "--limit", min=1, max=50, help="Max rulesets to return (public mode)."),
    offset: int = typer.Option(0, "--offset", min=0, help="Pagination offset (public mode)."),
) -> None:
    """List rulesets — by rulebook (new), by project (legacy), or the public showcase.

    Examples:

        aethis rulesets list aethis/uk-fsm                    # rulebook-scoped (new)
        aethis rulesets list rb_abc123                        # by rulebook_id
        aethis rulesets list --public                         # explicit: anonymous catalogue
        aethis rulesets list                                  # auto: showcase if no project context
        aethis rulesets list -p proj_i1HyinBtFJniayUC         # tenant-scoped (legacy)
    """
    if rulebook:
        _list_rulebook_rulesets(rulebook)
        return

    if public:
        _list_public(limit=limit, offset=offset)
        return

    # Resolve the project id without forcing a login first — if there's no
    # project context we want to fall through to the public catalogue rather
    # than ask the user to authenticate just to discover what's available.
    from aethis_cli.config import load_project_config, read_state
    from aethis_cli.errors import ProjectNotFound

    pid: Optional[str] = project_id
    if not pid:
        try:
            cfg = load_project_config()
            pid = read_state(cfg.config_path).get("project_id")
        except ProjectNotFound:
            pid = None

    if not pid:
        if not is_json_requested():
            console.print(
                "[dim]No project context — showing public showcase rulesets. "
                "Pass <rulebook> or --project-id <id> to list your own.[/dim]"
            )
        _list_public(limit=limit, offset=offset)
        return

    cfg, client = load_client_or_fallback()

    try:
        rulesets = client.list_rulesets(pid, status=status)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    if not rulesets:
        if is_json_requested():
            emit([])
        else:
            console.print("[dim]No rulesets found.[/dim]")
        return

    def _build_project_table() -> Table:
        columns = [
            Col("Ruleset ID", identifier=True, style="cyan"),
            Col("Name", drop=1),
            Col("Status"),
            Col("Fields", justify="right", drop=3),
            Col("Rules", justify="right", drop=4),
            Col("Version", drop=5),
            Col("Created", drop=2),
        ]
        rows = [
            [
                b["ruleset_id"],
                b.get("name") or EMPTY_CELL,
                b.get("status", ""),
                str(b.get("total_fields", 0)),
                str(b.get("total_rules", 0)),
                b.get("version", ""),
                b.get("created_at", "")[:10] if b.get("created_at") else "",
            ]
            for b in rulesets
        ]
        styles = ["dim" if b.get("status") == "archived" else None for b in rulesets]
        return identifier_table(f"Rulesets — {pid}", columns, rows, row_styles=styles)

    emit(rulesets, table=_build_project_table)


def _list_rulebook_rulesets(rulebook: str) -> None:
    """List rulesets in a rulebook using the Phase A.8 endpoint."""
    _cfg, client = load_client_or_fallback()
    try:
        resp = client.list_rulesets_in_rulebook(rulebook)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    rulesets = resp.get("rulesets", [])
    if not rulesets:
        if is_json_requested():
            emit([])
        else:
            console.print(
                f"[dim]No rulesets in rulebook {rulebook!r} yet. "
                "Create one with `aethis rulesets create <rulebook> <name>`.[/dim]"
            )
        return

    def _build_rulebook_table() -> Table:
        columns = [
            Col("Ruleset name", identifier=True, style="cyan"),
            Col("Display name", drop=1),
            Col("Versions", justify="right", drop=3),
            Col("Live version"),
            Col("States seen", drop=2),
        ]
        rows = [
            [
                r.get("ruleset_name", ""),
                r.get("display_name") or EMPTY_CELL,
                str(r.get("version_count", 0)),
                r.get("live_version") or EMPTY_CELL,
                ", ".join(r.get("states", [])) or EMPTY_CELL,
            ]
            for r in rulesets
        ]
        return identifier_table(f"Rulesets in {rulebook}", columns, rows)

    emit(rulesets, table=_build_rulebook_table)


# ============================================================================
# Phase B.1b — ruleset lifecycle commands scoped to a rulebook.
# ============================================================================


@rulesets_app.command(name="create")
def create_ruleset(
    rulebook: str = typer.Argument(..., help="Rulebook ID or slug to create the ruleset in."),
    ruleset_name: str = typer.Argument(..., help="Identifier-style name (lower_snake_case)."),
    display_name: Optional[str] = typer.Option(
        None,
        "--name",
        "-n",
        help=(
            "Human-readable display name. Defaults to a titlecased version "
            "of ruleset_name (`child_eligibility` → `Child Eligibility`)."
        ),
    ),
) -> None:
    """Create a new draft Ruleset within a Rulebook.

    The ruleset starts in `draft` state with no compiled DSL. Authoring
    (sources, guidance, generate, test) flows through the project-scoped
    endpoints today; a future phase wires those to the new ruleset path.

    Examples::

        aethis rulesets create aethis/uk-fsm child_eligibility
        aethis rulesets create rb_abc household_criteria \\
            -n "Household qualifying criteria"
    """
    if display_name is None:
        display_name = ruleset_name.replace("_", " ").title()

    _cfg, client = load_client_or_fallback()
    try:
        rs = client.create_ruleset_in_rulebook(rulebook, ruleset_name=ruleset_name, name=display_name)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    success(
        f"Created draft ruleset {rs['ruleset_name']!r} (bundle_id: {rs['bundle_id']}) in rulebook {rs['rulebook_id']}"
    )
    console.print_json(data=rs)


@rulesets_app.command(name="show")
def show_ruleset(
    rulebook: str = typer.Argument(..., help="Rulebook ID or slug."),
    ruleset_name: str = typer.Argument(..., help="Ruleset name within the rulebook."),
) -> None:
    """Show the version history for one ruleset_name in a rulebook."""
    _cfg, client = load_client_or_fallback()
    try:
        resp = client.show_ruleset_in_rulebook(rulebook, ruleset_name)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    versions = resp.get("versions", [])
    live_version = resp.get("live_version")
    display_name = resp.get("display_name")

    if is_json_requested():
        emit(resp)
        return

    console.print(
        f"[bold]{markup_safe(ruleset_name)}[/bold]  in  [cyan]{markup_safe(rulebook)}[/cyan]"
        + (f"  · [dim]{markup_safe(display_name)}[/dim]" if display_name else "")
    )
    if live_version:
        console.print(f"  live version: [green]{markup_safe(live_version)}[/green]")
    else:
        console.print("  [dim]no live version (never promoted)[/dim]")

    if not versions:
        return

    def _build_versions_table() -> Table:
        columns = [
            Col("bundle_id", identifier=True, style="cyan"),
            Col("Version", drop=1),
            Col("State"),
            Col("Created", drop=2),
        ]
        rows = [
            [
                v.get("bundle_id", ""),
                v.get("version", ""),
                v.get("state") or EMPTY_CELL,
                (v.get("created_at") or "")[:10],
            ]
            for v in versions
        ]
        styles = ["dim" if v.get("state") == "archived" else None for v in versions]
        return identifier_table("Versions", columns, rows, row_styles=styles)

    emit(versions, table=_build_versions_table)


@rulesets_app.command(name="promote-to-live")
def promote_ruleset(
    rulebook: str = typer.Argument(..., help="Rulebook ID or slug."),
    ruleset_name: str = typer.Argument(..., help="Ruleset name within the rulebook."),
    ruleset_id: str = typer.Argument(..., help="Specific ruleset version (bundle_id) to promote."),
    note: Optional[str] = typer.Option(
        None,
        "--note",
        help="Optional human-readable note recorded on the resulting RulebookVersion.",
    ),
) -> None:
    """Atomically promote a `testing`-state ruleset version to `live`.

    The candidate ruleset must already be in `testing` state. The
    operation atomically (1) demotes any prior live ruleset of the same
    name to `archived`, (2) promotes the candidate to `live`,
    (3) updates the rulebook's live_ruleset_pins, and (4) cuts a new
    Rulebook version.

    Example::

        aethis rulesets promote-to-live aethis/uk-fsm child_eligibility rs_abc \\
            --note "post-2026-04 statutory update"
    """
    _cfg, client = load_client_or_fallback()
    try:
        resp = client.promote_ruleset_to_live(
            rulebook,
            ruleset_name,
            ruleset_id=ruleset_id,
            note=note,
        )
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    success(f"Promoted ruleset {ruleset_name!r} version {ruleset_id} → live in rulebook {rulebook}")
    console.print(f"  new rulebook version: [green]v{markup_safe(resp.get('new_rulebook_version'))}[/green]")
    prior = resp.get("prior_live_archived_id")
    if prior:
        console.print(f"  prior live archived: [dim]{markup_safe(prior)}[/dim]")
    console.print(f"  cut reason: [dim]{markup_safe(resp.get('cut_reason'))}[/dim]")
    render_source_safeguards(resp)


def _build_ruleset_graph_nodes_table(nodes: list[dict], title: str) -> Table:
    table = Table(title=title)
    table.add_column("ID", style="cyan")
    table.add_column("Type")
    table.add_column("Label / rule text")
    table.add_column("Fields", justify="right")
    for n in nodes:
        display = n.get("display") or {}
        text = display.get("sentence") or n.get("label") or n.get("title") or "[dim]—[/dim]"
        table.add_row(
            markup_safe(n.get("id", "")),
            markup_safe(n.get("type", "")),
            markup_safe(text) if text != "[dim]—[/dim]" else text,
            str(len(n.get("fields", []) or [])),
        )
    return table


@rulesets_app.command(name="graph")
def graph_ruleset(
    ruleset_id: str = typer.Argument(..., help="Ruleset ID (e.g. example_ruleset:20260408-abc1234)."),
    mermaid: bool = typer.Option(
        False,
        "--mermaid",
        help="Print only the raw Mermaid diagram source (pipe into a Mermaid renderer).",
    ),
) -> None:
    """Show a single ruleset's dependency graph: field -> criterion -> group -> outcome.

    The single-ruleset (one-section) analogue of `aethis rulebooks graph`. No
    API key required for a public ruleset.

    Examples::

        aethis rulesets graph construction-all-risks:20260412-gold
        aethis rulesets graph construction-all-risks:20260412-gold --mermaid
        aethis --output json rulesets graph construction-all-risks:20260412-gold
    """
    require_ruleset_id(ruleset_id)
    _cfg, client = load_client_or_anon()
    try:
        result = client.get_ruleset_graph(ruleset_id)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    if mermaid:
        diagram = result.get("mermaid")
        if not diagram:
            console.print("[dim]No Mermaid diagram in the response.[/dim]")
            raise typer.Exit(code=1)
        print(diagram)
        return

    if is_json_requested():
        emit(result)
        return

    nodes = (result.get("graph") or {}).get("nodes", []) or []
    console.print(f"[bold]Graph[/bold] — {markup_safe(result.get('name') or ruleset_id)}")
    if result.get("slug"):
        console.print(f"  slug: [cyan]{markup_safe(result['slug'])}[/cyan]")

    if not nodes:
        console.print("[dim]No graph nodes in this ruleset.[/dim]")
        return

    console.print(_build_ruleset_graph_nodes_table(nodes, title=f"Nodes — {ruleset_id}"))
    if result.get("mermaid"):
        console.print("\n[dim]Mermaid diagram available — rerun with --mermaid to print it.[/dim]")


@rulesets_app.command(name="set-visibility")
def set_ruleset_visibility(
    ruleset_id: str = typer.Argument(
        ...,
        help="Ruleset ID (e.g. example_ruleset:20260408-abc1234). Not a slug or Project ID.",
    ),
    visibility: str = typer.Argument(..., help="'public' or 'private'."),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Make a ruleset public or private.

    Public means anyone, without an API key, can read its rules and evaluate it,
    and it is listed in the public catalogue. This needs the ruleset to be live
    (see ``promote-to-live``); if it is not live yet, it takes effect when it is
    promoted, with no further question.

    A ruleset published into a rulebook stays private until you change it here.
    """
    require_ruleset_id(ruleset_id)
    if classify_id(ruleset_id) != "ruleset":
        console.print("[red]Pass the ruleset ID, not the slug.[/red]")
        raise typer.Exit(code=1)
    if visibility not in ("public", "private"):
        console.print("[red]Visibility must be 'public' or 'private'.[/red]")
        raise typer.Exit(code=1)

    if visibility == "public":
        confirm_or_abort(
            f"Make ruleset {ruleset_id} public? Anyone will be able to read its rules and evaluate it "
            "without an API key, and it will be listed in the public catalogue. "
            "If it is not live yet, this happens when it is promoted",
            assume_yes=yes,
        )

    _cfg, client = load_client_or_fallback()

    try:
        result = client.set_ruleset_visibility(ruleset_id, visibility)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    previous = markup_safe(result.get("previous_visibility", "unknown"))
    success(f"Ruleset {markup_safe(ruleset_id)} is now {visibility} (was: {previous})")
    if visibility == "public":
        console.print(
            "[dim]Anyone can read its rules, evaluate it and find it in the public catalogue "
            "once the ruleset is live.[/dim]"
        )
    if result.get("description_sanitized"):
        warn("The ruleset description was cleared because it contained internal identifiers.")
    render_source_safeguards(result)


@rulesets_app.command(name="archive")
def archive_ruleset(
    ruleset_id: str = typer.Argument(
        ...,
        help="Ruleset ID (e.g. example_ruleset:20260408-abc1234). Not a Project ID.",
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Archive a ruleset (soft-delete, preserves all data)."""
    require_ruleset_id(ruleset_id)

    confirm_or_abort(f"Archive ruleset {ruleset_id}? This cannot be undone", assume_yes=yes)

    _cfg, client = load_client_or_fallback()

    try:
        result = client.archive_ruleset(ruleset_id)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    previous = markup_safe(result.get("previous_status", "unknown"))
    success(f"Ruleset {markup_safe(ruleset_id)} archived (was: {previous})")

    if result.get("warning"):
        warn(result["warning"])
