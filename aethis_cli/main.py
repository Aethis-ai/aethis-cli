"""aethis CLI — main entry point."""

from __future__ import annotations

import os
import sys
from importlib.metadata import entry_points
from typing import Optional

import httpx
import typer

from aethis_cli._terminal_safe import markup_safe
from aethis_cli._version import __version__
from aethis_cli.auth_helpers import RUNTIME
from aethis_cli.errors import AethisAPIError, AuthenticationError, AuthRequired, ConfigError
from aethis_cli.output import console, format_error_detail, render_api_error, render_transport_error
from aethis_cli.render import RUNTIME as RENDER_RUNTIME, OutputFormat
from aethis_cli.commands.account_cmd import account_app
from aethis_cli.commands.rulebooks_cmd import rulebooks_app
from aethis_cli.commands.rulesets_cmd import rulesets_app
from aethis_cli.commands.guidance_cmd import guidance_app
from aethis_cli.commands.mcp_cmd import mcp_app
from aethis_cli.commands.profile_cmd import profile_app
from aethis_cli.commands.projects_cmd import projects_app
from aethis_cli.commands.init_cmd import init
from aethis_cli.commands.login_cmd import login
from aethis_cli.commands.generate_cmd import generate, watch
from aethis_cli.commands.cancel_cmd import cancel
from aethis_cli.commands.refine_cmd import refine
from aethis_cli.commands.status_cmd import status
from aethis_cli.commands.test_cmd import test
from aethis_cli.commands.publish_cmd import publish
from aethis_cli.commands.review_cmd import review
from aethis_cli.commands.fields_cmd import fields_app
from aethis_cli.commands.explain_cmd import explain
from aethis_cli.commands.decide_cmd import decide
from aethis_cli.commands.usage_cmd import usage
from aethis_cli.commands.whoami_cmd import whoami
from aethis_cli.commands.update_cmd import update


PLUGIN_GROUP = "aethis_cli.plugins"


# Canonical error-envelope formatter lives in ``output`` so the top-level
# handler and the per-command ``error_panel`` render identically. Re-exported
# under the historical name for callers/tests that import it from ``main``.
_format_error_detail = format_error_detail


def _version_callback(value: bool) -> None:
    if value:
        print(f"aethis {__version__}")
        raise typer.Exit()


_APP_HELP = """
Author, test, and publish rulesets via the Aethis developer API.

Evaluation is open to everyone — no account, no API key, no sign-up:

    aethis rulesets list                # browse the public catalogue
    aethis fields -b <ruleset>          # show required fields
    aethis explain -b <ruleset>         # human-readable rules for a ruleset
    aethis decide -b <ruleset> -i '{"age": 21}'   # evaluate eligibility

Authoring is invite-only (API key required) — request access at
https://aethis.ai/developer-access:

    aethis login                        # sign in and cache your key
    aethis status                       # what server / key / project am I on?
    aethis projects list                # see all projects + latest rulesets
    aethis init                         # scaffold a new project dir
    aethis generate --poll              # generate + poll until done
    aethis cancel --project-id <id> --yes  # explicitly release a stuck run
    aethis test && aethis publish       # gate on tests, then publish

Exit codes: 0 success · 1 the call failed · 3 an input was rejected, so no
decision exists (see `aethis decide --help`).

Run `aethis <command> --help` for per-command examples.
"""


app = typer.Typer(
    name="aethis",
    help=_APP_HELP,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)


@app.callback(invoke_without_command=True)
def main(
    version: Optional[bool] = typer.Option(
        None, "--version", "-V", callback=_version_callback, is_eager=True, help="Show version and exit."
    ),
    no_prompt: bool = typer.Option(
        False,
        "--no-prompt",
        help="Never prompt for browser sign-in; fail fast if no API key is cached. Useful for scripts/CI.",
    ),
    api_key: Optional[str] = typer.Option(
        None,
        "--api-key",
        help="Use this API key for the duration of the command (overrides env / keychain / credentials).",
    ),
    base_url: Optional[str] = typer.Option(
        None,
        "--base-url",
        help=(
            "Override the API base URL for this command (e.g. local dev, "
            "staging). Equivalent to setting AETHIS_BASE_URL. Defaults to the "
            "active profile's base_url, or https://api.aethis.ai."
        ),
    ),
    profile: Optional[str] = typer.Option(
        None,
        "--profile",
        help=(
            "Use a named credential profile for this command (overrides "
            "AETHIS_PROFILE and the sticky default). Pass 'anonymous' to force "
            "unsigned mode. Manage with `aethis profile`."
        ),
    ),
    output: Optional[OutputFormat] = typer.Option(
        None,
        "--output",
        case_sensitive=False,
        help=(
            "Output format for list/show commands: `table` (default on a TTY) "
            "or `json` (default when piped). JSON is pipe-friendly: no ANSI, "
            "no banners, no progress text."
        ),
    ),
    json_fields: Optional[str] = typer.Option(
        None,
        "--json",
        help=(
            "Emit JSON with only the named comma-separated fields "
            "(e.g. --json id,name). Implies --output json. To see the raw "
            "payload (all fields), use --output json instead."
        ),
    ),
    jq_expr: Optional[str] = typer.Option(
        None,
        "--jq",
        help=(
            "Pipe JSON output through `jq` before printing. Requires the `jq` "
            "binary on PATH (`brew install jq` / `apt install jq`)."
        ),
    ),
) -> None:
    """CLI for the Aethis developer API — author, test, and publish rulesets."""
    # Stash root-level flags on the lazy-auth runtime so commands and the
    # HTTP client can consult them without each accepting these flags
    # individually. Env vars still win over absent flags so existing scripts
    # keep working.
    RUNTIME.no_prompt = no_prompt
    RUNTIME.api_key_override = api_key
    RUNTIME.base_url_override = base_url
    RUNTIME.profile_override = profile
    if api_key:
        from aethis_cli.config import ANONYMOUS_PROFILE, active_profile_name

        if active_profile_name() == ANONYMOUS_PROFILE:
            raise typer.BadParameter(
                "--api-key cannot be combined with the 'anonymous' profile, which sends no key. "
                "Drop --api-key, or select a different profile.",
                param_hint="--api-key",
            )
    if base_url:
        # Make AETHIS_BASE_URL the single source of truth for downstream
        # code paths (AETHIS_BASE_URL consumers: status, login)
        # that read the env var directly.
        os.environ["AETHIS_BASE_URL"] = base_url
    if api_key:
        os.environ["AETHIS_API_KEY"] = api_key

    # Mirror rendering flags onto the renderer's RUNTIME singleton.
    RENDER_RUNTIME.output = output
    RENDER_RUNTIME.json_fields = json_fields
    RENDER_RUNTIME.jq_expr = jq_expr


app.add_typer(account_app, name="account")
app.add_typer(rulebooks_app, name="rulebooks")
app.add_typer(rulesets_app, name="rulesets")
app.add_typer(guidance_app, name="guidance")
app.add_typer(mcp_app, name="mcp")
app.add_typer(profile_app, name="profile")
app.add_typer(projects_app, name="projects")
app.add_typer(fields_app, name="fields")
app.command()(init)
app.command()(login)
app.command()(generate)
app.command()(watch)
app.command()(cancel)
app.command()(refine)
app.command()(status)
app.command(name="test")(test)
app.command()(publish)
app.command()(review)
app.command()(explain)
app.command()(decide)
app.command()(whoami)
app.command()(usage)
app.command()(update)


def _load_plugins(target: typer.Typer) -> None:
    """Discover and register third-party plugins.

    A plugin declares an entry point in the `aethis_cli.plugins` group pointing
    at a callable `register(app: typer.Typer) -> None`. Plugins are loaded on
    every invocation; a failure in one plugin prints a warning but never breaks
    the CLI.
    """
    try:
        plugins = entry_points(group=PLUGIN_GROUP)
    except Exception:
        return
    for ep in plugins:
        try:
            register = ep.load()
            register(target)
        except Exception as exc:
            print(f"[aethis] plugin {ep.name!r} failed to load: {exc}", file=sys.stderr)


_load_plugins(app)


def cli() -> None:
    """Entry point wrapper that catches config/auth errors cleanly."""
    from aethis_cli.update_check import start_background_check

    start_background_check("aethis-cli", __version__)
    try:
        app()
    except ConfigError as e:
        console.print(f"[red]Error:[/red] {markup_safe(e)}")
        raise SystemExit(1)
    except AuthRequired:
        # Lazy-auth helper already printed the user-facing line before raising
        # (so CliRunner-style tests / direct app() callers see it too). Just
        # exit cleanly here.
        raise SystemExit(1)
    except AuthenticationError as e:
        console.print(f"[red]Auth error:[/red] {markup_safe(e)}")
        raise SystemExit(1)
    except AethisAPIError as e:
        render_api_error(e.status_code, e.detail)
        raise SystemExit(1)
    except httpx.InvalidURL as e:
        # Not an HTTPError. An id with a control character in it (from the
        # command line or .aethis/state.json) ends up in the request path.
        console.print(
            f"[red]Invalid request URL: {markup_safe(e)}.[/red]\n"
            "[dim]Check the ids you passed and those in .aethis/state.json.[/dim]",
            highlight=False,
        )
        raise SystemExit(1)
    except httpx.HTTPError as e:
        # Unreachable / slow API, DNS failure, TLS error, etc. Render one
        # actionable line instead of a raw traceback (pretty_exceptions is
        # disabled). A command that has cleanup of its own to do on this path
        # catches it first and renders the same line via the same helper.
        render_transport_error(e)
        raise SystemExit(1)


if __name__ == "__main__":
    cli()
