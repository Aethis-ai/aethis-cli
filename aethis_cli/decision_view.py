"""Human-readable rendering of a decision response.

Three things arrive together in a decision response and a developer needs to
tell them apart at a glance:

* **Result** -- what the caller may act on, plus the immutable identity of the
  rule artefact that produced it (so the same answer can be reproduced later).
* **Logic trace** -- which criteria the engine evaluated and how they came
  out. Explanatory, never a second decision: a criterion may read
  ``satisfied`` inside a response whose result is ``undetermined``, and
  aggregating criterion statuses to re-derive an outcome is exactly the
  mistake the separation is here to prevent.
* **Sources** -- the publish-validated citations behind the criteria: the
  document, its authority and licence, the verbatim quoted text, a
  self-locating deep link, and the digest of the bytes verified at publish
  time.

The renderers live here rather than inside the command modules so ``decide``
and ``explain`` present the same information the same way.
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping, Optional

from aethis_cli import contract
from aethis_cli._terminal_safe import markup_safe, safe_text
from aethis_cli.output import console


def print_blocking_errors(response: Mapping[str, Any]) -> None:
    """Render the blocking-input-error block.

    Printed *instead of* a verdict: an input the ruleset could not apply means
    no terminal result exists, so there is nothing to report but the errors
    and how to fix them.
    """
    errors = contract.blocking_field_errors(response)
    if not errors:
        return

    console.print("\n[bold]Result[/bold]")
    console.print("  [red]blocked[/red] -- one or more inputs were rejected, so there is no decision.")
    console.print("  [dim]No result is defined when the input set was rejected.[/dim]")

    console.print("\n[bold]Rejected inputs[/bold]")
    for field_id, message in errors.items():
        console.print(f"  [red]x[/red] {markup_safe(field_id)}", highlight=False)
        console.print(f"    {safe_text(message)}", style="dim", markup=False, highlight=False)

    console.print("\n[dim]Check each field id and value type against `aethis fields -b <ruleset>`, then re-run.[/dim]")

    # Read the violations off the guard's own record when the response has
    # already been guarded (the renderers all work on guarded payloads, whose
    # contradictions have been scrubbed and would therefore no longer be
    # detectable by re-deriving them here).
    note = response.get(contract.CONTRACT_NOTE_KEY)
    if isinstance(note, dict):
        violations = note.get("violations") or []
    else:
        violations = contract.contract_violations(response)
    for violation in violations:
        console.print(f"[yellow]![/yellow] Contract violation: {markup_safe(violation)}", highlight=False)


def print_identity(response: Mapping[str, Any], *, heading: bool = True) -> None:
    """Render the immutable identity of the artefact behind a response."""
    ident = contract.resolved_identity(response)
    if heading:
        console.print("\n[bold]Ruleset identity[/bold]")

    if ident.slug:
        console.print(f"  Slug:      {markup_safe(ident.slug)}", highlight=False)
    if ident.ruleset_id:
        console.print(f"  Ruleset:   {markup_safe(ident.ruleset_id)}", highlight=False)
    if ident.rulebook_id:
        console.print(f"  Rulebook:  {markup_safe(ident.rulebook_id)}", highlight=False)
    if ident.ruleset_version:
        unresolved_leaf = ident.ruleset_version == contract.UNRESOLVED_VERSION and not ident.rulebook_id
        if unresolved_leaf:
            # A published leaf must never report this; say why it matters.
            console.print(
                f"  Version:   [red]{markup_safe(ident.ruleset_version)}[/red] "
                "[dim](a published ruleset should always resolve a version)[/dim]",
                highlight=False,
            )
        elif ident.ruleset_version == contract.UNRESOLVED_VERSION:
            # Legal for a composite: rulebooks do not yet resolve a single
            # composition version, so this is expected rather than wrong.
            console.print(
                "  Version:   unknown [dim](rulebooks do not yet report a resolved composition version)[/dim]",
                highlight=False,
            )
        else:
            console.print(f"  Version:   {markup_safe(ident.ruleset_version)}", highlight=False)
    if ident.content_digest:
        console.print(f"  Digest:    {markup_safe(ident.content_digest)}", highlight=False)
    if ident.engine_version:
        console.print(f"  Engine:    {markup_safe(ident.engine_version)}", highlight=False)
    if ident.decision_id:
        console.print(f"  Decision id: {markup_safe(ident.decision_id)}", highlight=False)
    if ident.inputs_hash:
        console.print(f"  Inputs hash: {markup_safe(ident.inputs_hash)}", highlight=False)

    if ident.unresolved:
        console.print(
            "  [yellow]![/yellow] Unresolved: "
            + markup_safe(", ".join(ident.unresolved))
            + " -- this result cannot be reproduced from the response alone.",
            highlight=False,
        )


def _print_reference(
    reference: Mapping[str, Any],
    indent: str = "      ",
    *,
    base_url: Optional[str] = None,
) -> None:
    title = reference.get("title") or reference.get("source_id") or "(untitled source)"
    authority = reference.get("authority")
    kind = contract.reference_target_kind(reference)
    header = f"{indent}[cyan]{markup_safe(title)}[/cyan]"
    if authority:
        header += f" [dim]-- {markup_safe(authority)}[/dim]"
    if kind == "artefact":
        header += " [magenta](uploaded artefact)[/magenta]"
    console.print(header, highlight=False)

    locator = reference.get("locator")
    if locator:
        console.print(f"{indent}  Locator:  {safe_text(locator)}", style="dim", markup=False, highlight=False)

    quote = contract.quoted_text(reference)
    if quote:
        console.print(f'{indent}  Quote:    "{safe_text(quote)}"', markup=False, highlight=False)

    link = contract.reference_link(reference, base_url)
    if link:
        label = "Download:" if kind == "artefact" else "Link:    "
        console.print(f"{indent}  {label} {safe_text(link)}", style="dim", markup=False, highlight=False)

    # v1 (URL) and v2 (artefact) references resolve to retained bytes by
    # different routes, and only one of them is publicly fetchable. Saying so
    # is the difference between "here is the document" and "here is a link
    # that will 401 for anyone without this project's key".
    if kind == "artefact":
        console.print(
            f"{indent}  Retained: uploaded snapshot, verified at publish "
            f"-- authenticated download (needs an API key with projects:read on this project)",
            style="dim",
            markup=False,
            highlight=False,
        )
    elif reference.get("snapshot"):
        console.print(
            f"{indent}  Retained: snapshot of the fetched page kept at publish",
            style="dim",
            markup=False,
            highlight=False,
        )

    version = reference.get("source_version") or reference.get("source_date")
    if version:
        console.print(f"{indent}  Source:   {safe_text(version)}", style="dim", markup=False, highlight=False)

    licence = reference.get("licence")
    verified = reference.get("verified_at")
    if licence or verified:
        bits = []
        if licence:
            bits.append(f"licence {licence}")
        if verified:
            bits.append(f"verified {verified}")
        console.print(f"{indent}  {safe_text(', '.join(bits))}", style="dim", markup=False, highlight=False)

    digest = reference.get("content_digest")
    if digest:
        console.print(f"{indent}  Digest:   {safe_text(digest)}", style="dim", markup=False, highlight=False)

    gaps = contract.source_reference_gaps(reference)
    if gaps:
        console.print(
            f"{indent}  [yellow]![/yellow] Incomplete reference -- missing: {', '.join(gaps)}",
            highlight=False,
        )


def print_sources(
    cited: Iterable[contract.CitedCriterion],
    *,
    empty_note: Optional[str] = None,
    base_url: Optional[str] = None,
) -> None:
    """Render the supporting-source block.

    ``empty_note`` is printed when nothing was cited -- silence would read as
    "no sources needed" rather than "this ruleset publishes none", and the
    difference matters to anyone auditing a decision.
    """
    cited = list(cited)
    console.print("\n[bold]Sources[/bold]")
    if not cited:
        console.print(
            f"  [dim]{empty_note or 'No published source references for this ruleset.'}[/dim]",
            highlight=False,
        )
        return

    for entry in cited:
        label = entry.title or entry.criterion_id
        cid = entry.criterion_id
        suffix = f" [dim]({markup_safe(cid)})[/dim]" if cid and cid != label else ""
        console.print(f"\n  {markup_safe(label)}{suffix}", highlight=False)
        for reference in entry.references:
            _print_reference(reference, base_url=base_url)


__all__ = ["print_blocking_errors", "print_identity", "print_sources"]
