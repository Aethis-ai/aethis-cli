"""aethis projects — list, show, and archive authoring projects."""

from __future__ import annotations

import typer
from rich.table import Table

from aethis_cli._terminal_safe import markup_safe
from aethis_cli.config import load_client_or_fallback
from aethis_cli.errors import AethisAPIError
from aethis_cli.output import console, error_panel, success
from aethis_cli.prompts import confirm_or_abort
from aethis_cli.render import Col, emit, identifier_table, is_json_requested

projects_app = typer.Typer(
    name="projects",
    help="List, show, and archive authoring projects.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)


@projects_app.command(name="list")
def list_projects(
    include_archived: bool = typer.Option(False, "--include-archived", help="Include archived projects"),
) -> None:
    """List all projects.

    Examples:

        aethis projects list
        aethis projects list --include-archived
    """
    _cfg, client = load_client_or_fallback()

    try:
        projects = client.list_projects(include_archived=include_archived)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    if not projects:
        if is_json_requested():
            emit([])
        else:
            console.print("[dim]No projects found.[/dim]")
        return

    def _build_projects_table() -> Table:
        columns = [
            Col("Project ID", identifier=True, style="cyan"),
            Col("Name", drop=1),
            Col("Status", drop=2),
            Col("Ruleset", identifier=True),
            Col("Created", drop=3),
        ]
        rows = [
            [
                p["project_id"],
                p["name"],
                p.get("status", ""),
                p.get("latest_ruleset_id") or "",
                p.get("created_at", "")[:10] if p.get("created_at") else "",
            ]
            for p in projects
        ]
        styles = ["dim" if p.get("status") == "archived" else None for p in projects]
        return identifier_table("Projects", columns, rows, row_styles=styles)

    emit(projects, table=_build_projects_table)
    if not is_json_requested():
        console.print(
            "[dim]Tip: copy a Ruleset value and run "
            "`aethis explain -b <ruleset>` or `aethis decide -b <ruleset> -i '{...}'`.[/dim]"
        )


@projects_app.command(name="show")
def show_project(
    project_id: str = typer.Argument(..., help="Project ID (proj_...)"),
) -> None:
    """Show project details."""
    _cfg, client = load_client_or_fallback()

    try:
        p = client.get_project(project_id)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    if is_json_requested():
        emit(p)
        return

    console.print(f"[bold]{markup_safe(p['name'])}[/bold] ({markup_safe(p['project_id'])})")
    console.print(f"  Section:  {markup_safe(p.get('section_id', ''))}")
    console.print(f"  Status:   {markup_safe(p['status'])}")
    console.print(f"  Ruleset:   {markup_safe(p.get('latest_ruleset_id') or 'none')}")
    console.print(f"  Tests:    {markup_safe(p.get('test_case_count', 0))}")
    console.print(f"  Created:  {markup_safe(p.get('created_at', '')[:19])}")
    console.print(f"  Updated:  {markup_safe(p.get('updated_at', '')[:19])}")


@projects_app.command(name="archive")
def archive_project(
    project_id: str = typer.Argument(..., help="Project ID (proj_...)"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip confirmation"),
) -> None:
    """Archive a project (soft-delete, preserves all data).

    Its rulesets are not archived. Archive each one with `aethis rulesets archive`.
    """
    confirm_or_abort(f"Archive project {project_id}? This cannot be undone", assume_yes=yes)

    _cfg, client = load_client_or_fallback()

    try:
        result = client.archive_project(project_id)
    except AethisAPIError as e:
        error_panel(e)
        raise typer.Exit(code=1)

    previous = markup_safe(result.get("previous_status", "unknown"))
    success(f"Project {markup_safe(project_id)} archived (was: {previous})")
    console.print(
        "  Its rulesets were not archived. To list them:\n"
        f"    aethis rulesets list -p {markup_safe(project_id)}\n"
        "  The list covers the project's section, so it may include other projects' rulesets.\n"
        "  Check each one, then: aethis rulesets archive <ruleset_id>",
        soft_wrap=True,
    )
