"""aethis login — authenticate via browser or store an existing API key."""

from __future__ import annotations

import os
from typing import Optional

import typer
from rich.markup import escape

from aethis_cli.config import (
    ANONYMOUS_PROFILE,
    DEFAULT_PROFILE,
    active_profile_name,
    check_save_target,
    credentials_path,
    parse_credential_base_url,
    resolve_credential_base_url,
    set_profile,
)
from aethis_cli.errors import ConfigError
from aethis_cli.output import console, format_response_error, info, success

_KEYRING_SERVICE = "aethis-cli"
_KEYRING_USERNAME = "api_key"


def _save_to_keyring(api_key: str) -> bool:
    """Attempt to store key in OS keychain. Returns True on success."""
    try:
        import keyring

        keyring.set_password(_KEYRING_SERVICE, _KEYRING_USERNAME, api_key)
        return True
    except Exception:
        return False


def save_api_key(api_key: str, *, profile: Optional[str] = None, announce: bool = True) -> None:
    """Save API key to the best available credential store for ``profile``.

    Public helper so the lazy-auth flow can persist a freshly minted key
    without going through the typer command. ``announce`` controls whether
    the success line is printed (the inline-login path prints its own).

    Resolution:
    * ``profile=None`` → use the currently active profile.
    * Default profile → try OS keychain first (legacy single-key location);
      fall back to the credentials file's ``profiles.default`` slot.
    * Any other profile → write directly to the credentials file.
    * Reserved ``anonymous`` profile → refuse.
    """
    target = profile or active_profile_name()
    if target == ANONYMOUS_PROFILE:
        raise ConfigError(
            f"Cannot save a key to the reserved '{ANONYMOUS_PROFILE}' profile. "
            "Pick a different profile name with --profile."
        )

    if target == DEFAULT_PROFILE and _save_to_keyring(api_key):
        if announce:
            success("API key saved to system keychain (profile: default).")
        return

    set_profile(target, api_key=api_key)
    if announce:
        if target == DEFAULT_PROFILE:
            info("keyring not available — key saved to file (install 'keyring' for OS keychain)")
        success(f"API key saved to {credentials_path()} (profile: {target}).")


# Backwards-compatible alias used internally by this module.
_save_key = save_api_key


def run_browser_login(base_url: str, timeout: int = 120, *, profile: Optional[str] = None) -> Optional[str]:
    """Run the full browser OAuth + key-mint flow and return the new API key.

    On success, persists the key to the keychain/credentials file and returns
    it. Returns ``None`` if any step fails fatally — callers should treat that
    as "user must run ``aethis login`` interactively". Diagnostic output is
    printed via ``console`` along the way.

    This is the re-usable kernel of the ``aethis login`` command, factored out
    so the lazy-auth helper can trigger the same flow on a 401 / first
    authenticated call.
    """
    from aethis_cli.auth import authenticate_with_clerk
    from aethis_cli.errors import AuthenticationError

    # Every caller funnels through here, so this is the one place that decides
    # where the sign-in token goes and which profile the minted key is saved to:
    # the server the user selected for the target profile, nothing else.
    target = profile or active_profile_name()
    server, source = resolve_credential_base_url(target)
    if parse_credential_base_url(base_url) != server:
        raise ConfigError(
            f"Refusing to sign in: that server is not the one profile '{target}' uses. "
            "Set AETHIS_BASE_URL (or --base-url), or select a profile whose base_url is that server."
        )
    check_save_target(server, source, target, "login")
    base_url = server

    clerk_domain = os.environ.get("AETHIS_CLERK_DOMAIN", "clerk.aethis.ai")
    clerk_client_id = os.environ.get("AETHIS_CLERK_CLIENT_ID", "gEiHOxoeLgZJifjf")

    info("Opening browser for sign-in...")
    console.print(f"Waiting for authentication ({timeout}s timeout)...\n")

    try:
        access_token = authenticate_with_clerk(clerk_domain, clerk_client_id, timeout)
    except AuthenticationError as e:
        console.print(f"[red]{e}[/red]")
        return None
    except OSError as e:
        console.print(f"[yellow]Could not open a browser ({e}).[/yellow]")
        return None

    success("Signed in.")

    import httpx

    info("Creating API key...")
    try:
        resp = httpx.post(
            f"{base_url}/api/v1/keys/",
            headers={"Authorization": f"Bearer {access_token}"},
            json={
                "name": "cli-login",
                "scopes": [
                    "decide",
                    "projects:read",
                    "projects:write",
                    "rulesets:read",
                    "rulesets:explain",
                    "rulesets:write",
                ],
                "rate_limit_tier": "free",
            },
            timeout=15.0,
        )
    except httpx.HTTPError as e:
        console.print(f"[yellow]Could not reach API at {escape(base_url)}: {escape(str(e))}[/yellow]")
        return None

    if resp.status_code != 201:
        reason = format_response_error(resp)
        console.print(
            f"[yellow]Key creation failed (HTTP {resp.status_code}){escape(f': {reason}' if reason else '')}[/yellow]"
        )
        return None

    data = resp.json()
    full_key = data.get("full_key")
    if not full_key:
        console.print("[yellow]Unexpected API response.[/yellow]")
        return None

    save_api_key(full_key, profile=profile)
    return full_key


def _validate_key(api_key: str, base_url: str) -> bool:
    """Quick check that the key is accepted by the API."""
    import httpx

    try:
        resp = httpx.get(
            f"{base_url}/api/v1/public/projects/",
            headers={"X-API-Key": api_key},
            timeout=10.0,
        )
        return resp.status_code != 401
    except httpx.HTTPError:
        return True  # Network error — don't block save, let commands fail with context


def _prompt_manual_key(base_url: str, *, profile: Optional[str] = None) -> None:
    """Fall back to manual key entry."""
    console.print()
    console.print("If you already have an API key, paste it here. Press Ctrl-C to stop.")
    api_key = typer.prompt("API key")
    if not api_key.strip():
        console.print("[red]No key entered.[/red]")
        raise typer.Exit(code=1)
    api_key = api_key.strip()
    if not _validate_key(api_key, base_url):
        console.print("[red]That key was rejected by the API (HTTP 401). Check it and try again.[/red]")
        raise typer.Exit(code=1)
    _save_key(api_key, profile=profile)


def login(
    api_key: Optional[str] = typer.Option(
        None,
        "--api-key",
        "-k",
        help="Paste an existing API key instead of browser sign-in.",
    ),
    timeout: int = typer.Option(120, "--timeout", help="Browser auth timeout in seconds"),
    profile: Optional[str] = typer.Option(
        None,
        "--profile",
        help=(
            "Save the new key into a named profile slot instead of the active one. "
            "Useful for keeping admin and dev personas side-by-side."
        ),
    ),
) -> None:
    """Sign in and store an API key locally. First-time setup — this is all you need."""
    if profile == ANONYMOUS_PROFILE:
        console.print(
            f"[red]Cannot log in to the reserved '{ANONYMOUS_PROFILE}' profile — it always means 'use no key'.[/red]"
        )
        raise typer.Exit(code=1)

    target_profile = profile or active_profile_name()
    try:
        base_url, source = resolve_credential_base_url(target_profile)
    except ConfigError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        raise typer.Exit(code=1) from None
    label = {"env": "from AETHIS_BASE_URL", "profile": "from profile", "default": "default"}[source]
    info(f"Target server: {escape(base_url)} ({label}; profile: {escape(target_profile)})")
    try:
        check_save_target(base_url, source, target_profile, "login")
    except ConfigError as e:
        console.print(f"[red]{escape(str(e))}[/red]")
        raise typer.Exit(code=1) from None
    if api_key:
        if not _validate_key(api_key, base_url):
            console.print("[red]That key was rejected by the API (HTTP 401). Check it and try again.[/red]")
            raise typer.Exit(code=1)
        _save_key(api_key, profile=profile)
        return

    full_key = run_browser_login(base_url, timeout=timeout, profile=profile)
    if full_key is None:
        # Browser flow failed at some step — fall through to manual paste so
        # the user can still complete login on a headless box.
        _prompt_manual_key(base_url, profile=profile)
        return

    success("Ready to use. Try: aethis status")
    info("Tip: run `aethis status` to verify, or `aethis account keys` to see all your keys.")
