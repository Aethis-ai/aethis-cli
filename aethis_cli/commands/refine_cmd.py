"""aethis refine — add an optional hint, then make the minimal edit to fix failing
tests (finding-driven incremental re-authoring, seeded from the active ruleset)."""

from __future__ import annotations

from typing import Optional
from pathlib import Path

import typer

from aethis_cli.commands.generate_cmd import (
    DEFAULT_POLL_TIMEOUT,
    NO_PROGRESS_HELP,
    POLL_TIMEOUT_HELP,
    _run_generate,
)


def refine(
    model: Optional[str] = typer.Option(
        None, "--model", help="Authoring model id (default: the engine's choice; the engine validates it)"
    ),
    thinking: Optional[str] = typer.Option(
        None, "--thinking", help="Per-generation thinking: disabled, adaptive, or enabled:N"
    ),
    hint: Optional[str] = typer.Option(None, "--hint", help="Guidance hint to add before refining"),
    project_id: Optional[str] = typer.Option(None, "--project-id", "-p"),
    seed_ruleset_id: Optional[str] = typer.Option(
        None,
        "--seed-ruleset-id",
        help="Ruleset to seed from (defaults to the section's active ruleset)",
    ),
    no_publish: bool = typer.Option(
        False,
        "--no-publish",
        help="Leave the refined ruleset unpublished (a draft) instead of activating it",
    ),
    poll: bool = typer.Option(True, "--poll/--no-poll", help="Poll until refinement completes"),
    timeout: int = typer.Option(DEFAULT_POLL_TIMEOUT, "--timeout", "-t", help=POLL_TIMEOUT_HELP),
    acceptance_contract: Optional[Path] = typer.Option(
        None,
        "--acceptance-contract",
        help="Versioned JSON acceptance contract to atomically replace project tests",
    ),
    no_progress: bool = typer.Option(False, "--no-progress", help=NO_PROGRESS_HELP),
) -> None:
    """Refine the active ruleset: add an optional --hint, then make the minimal
    edit to fix failing test cases (seeded from the section's active ruleset)
    rather than re-authoring the whole section. Use ``aethis generate`` for a
    from-scratch build.
    """
    _run_generate(
        project_id=project_id,
        poll=poll,
        timeout=timeout,
        mode="refine",
        seed_ruleset_id=seed_ruleset_id,
        extra_hint=hint,
        no_publish=no_publish,
        model=model,
        acceptance_contract=acceptance_contract,
        thinking=thinking,
        no_progress=no_progress,
    )
