"""aethis update — update the CLI to the latest release."""

from __future__ import annotations

import importlib
import json
import subprocess
import sys

import typer

from aethis_cli._version import __version__
from aethis_cli.output import console
from aethis_cli.update_check import (
    _RELEASES_PAGE_URL,
    _detect_install_method,
    _fetch_github_releases,
    _fetch_latest_pypi,
    _is_newer,
    _parse_version,
    _save_cache,
)

PACKAGE = "aethis-cli"
_CHANGELOG_MAX_ENTRIES = 5
_CHANGELOG_NOTE_MAX_CHARS = 600


def _is_editable_install(package: str) -> bool:
    """True when the package was installed editable (a development checkout)."""
    try:
        from importlib.metadata import distribution

        raw = distribution(package).read_text("direct_url.json")
    except Exception:
        return False
    if not raw:
        return False
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return False
    dir_info = data.get("dir_info")
    return isinstance(dir_info, dict) and bool(dir_info.get("editable"))


def _releases_in_range(releases: list[tuple[str, str, str]], current: str, latest: str) -> list[tuple[str, str, str]]:
    """Filter releases to tags in the semver range (current, latest], newest first.

    #526 backfilled only the latest tag per repo (no historical backfill), so
    the range is expected to be sparse — this just returns what exists.
    """
    current_v = _parse_version(current)
    latest_v = _parse_version(latest)
    tagged = []
    for tag, title, notes in releases:
        v = _parse_version(tag.lstrip("v"))
        if current_v < v <= latest_v:
            tagged.append((v, tag, title, notes))
    tagged.sort(key=lambda item: item[0], reverse=True)
    return [(tag, title, notes) for _, tag, title, notes in tagged[:_CHANGELOG_MAX_ENTRIES]]


def _print_fallback() -> None:
    console.print(f"[dim]See what's new: {_RELEASES_PAGE_URL}[/dim]")


def _print_whats_new(current: str, latest: str) -> None:
    """Print changelog entries between `current` and `latest`; never raises.

    Falls back to a link to the Releases page on any failure (fetch, filter,
    or render) or empty result — the changelog is a nice-to-have, never a
    reason to break `aethis update`. The whole body is wrapped, not just the
    fetch: `_fetch_github_releases` already sanitizes its output, so the
    render loop shouldn't be reachable with bad data today, but the
    "never raises" contract must be self-contained rather than depend on
    that invariant holding for every future caller/sanitizer change
    (defense-in-depth).
    """
    try:
        entries = _releases_in_range(_fetch_github_releases(), current, latest)
        if not entries:
            _print_fallback()
            return

        console.print("\n[bold]What's new:[/bold]")
        for tag, title, notes in entries:
            # style= (not inline markup) + markup=False/highlight=False: title/notes
            # are untrusted external text (a Release title could itself contain
            # `[brackets]`) — never let it be parsed as Rich markup.
            console.print(f"\n{title or tag}", style="bold", markup=False, highlight=False)
            text = (notes or "").strip()
            if len(text) > _CHANGELOG_NOTE_MAX_CHARS:
                text = text[:_CHANGELOG_NOTE_MAX_CHARS].rstrip() + "…"
            if text:
                console.print(text, markup=False, highlight=False)
    except Exception:
        _print_fallback()


def _upgrade_argv(method: str, package: str) -> list[str]:
    """Map a detected install method to the argv that upgrades it."""
    if method == "uv":
        # `uv tool upgrade` honours the install receipt, so extra
        # `--with` requirements (e.g. staff plugins) are preserved.
        # `uv tool install --upgrade` would re-resolve without them.
        return ["uv", "tool", "upgrade", package]
    if method == "pipx":
        return ["pipx", "upgrade", package]
    return [sys.executable, "-m", "pip", "install", "--upgrade", package]


def _installed_version(package: str) -> str | None:
    """The version on disk now, or None if it cannot be read.

    Not `__version__`: that is what this process loaded before the upgrade ran.
    """
    try:
        from importlib.metadata import version

        importlib.invalidate_caches()
        return version(package)
    except Exception:
        return None


def _print_not_updated_hint(method: str, package: str) -> None:
    if method == "uv":
        console.print(
            "If it was installed with an exact version pin, reinstall with the command below "
            "(add any `--with` extras again):"
        )
        console.print(f"uv tool install {package}@latest", markup=False, highlight=False, soft_wrap=True)
    elif method == "pipx":
        console.print("If it was installed with an exact version pin, reinstall with:")
        console.print(f"pipx install --force {package}", markup=False, highlight=False, soft_wrap=True)
    else:
        console.print("Upgrade it with the installer you used, and check for an exact version pin.")


def update(
    check: bool = typer.Option(
        False,
        "--check",
        help="Only check whether a newer release exists; don't install anything.",
    ),
) -> None:
    """Update the aethis CLI to the latest release.

    Detects how the CLI was installed (uv tool, pipx, or pip) and runs the
    matching upgrade command. Use --check to see what's available without
    changing anything.
    """
    console.print(f"[dim]Current version: {__version__}[/dim]")
    latest = _fetch_latest_pypi(PACKAGE)
    if latest is None:
        console.print(
            "[red]Error:[/red] could not reach PyPI to look up the latest release. "
            "Check your network connection and try again."
        )
        raise typer.Exit(code=1)

    # Refresh the banner cache so the exit-time notice agrees with what we
    # just learned (and goes quiet after a successful update).
    _save_cache(latest)

    if not _is_newer(latest, __version__):
        console.print(f"[green]✓ Already up to date[/green] (aethis-cli {__version__}).")
        return

    console.print(f"[bold]New release available:[/bold] {__version__} → {latest}")
    _print_whats_new(__version__, latest)

    if check:
        console.print("[dim]Run `aethis update` to install it.[/dim]")
        return

    if _is_editable_install(PACKAGE):
        console.print(
            "[yellow]This looks like a development (editable) install.[/yellow]\n"
            "[dim]Update your checkout instead: git pull && uv sync[/dim]"
        )
        raise typer.Exit(code=1)

    method = _detect_install_method(PACKAGE)
    argv = _upgrade_argv(method, PACKAGE)
    console.print(f"[dim]Running: {' '.join(argv)}[/dim]")
    try:
        result = subprocess.run(argv)
    except FileNotFoundError:
        console.print(
            f"[red]Error:[/red] `{argv[0]}` not found on PATH. Upgrade manually with your installer of choice."
        )
        raise typer.Exit(code=1)
    if result.returncode != 0:
        console.print(f"[red]Upgrade command failed[/red] (exit code {result.returncode}).")
        raise typer.Exit(code=result.returncode)

    # Exit code 0 is not proof: `uv tool upgrade` exits 0 when a pin stops it.
    installed = _installed_version(PACKAGE)
    if installed is None:
        console.print(
            "[red]Error:[/red] the upgrade command finished, but the installed version could not be read. "
            "Run `aethis --version` to check it."
        )
        raise typer.Exit(code=1)
    if not _is_newer(installed, __version__):
        console.print(f"[red]Error:[/red] the upgrade did not take effect: aethis-cli is still {installed}.")
        _print_not_updated_hint(method, PACKAGE)
        raise typer.Exit(code=1)

    console.print(f"[green]✓ Updated[/green] aethis-cli {__version__} → {installed}.")
    if _is_newer(latest, installed):
        console.print(f"[yellow]The latest release is {latest}; this install stopped at {installed}.[/yellow]")
