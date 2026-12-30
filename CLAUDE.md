# CLAUDE.md

Agent notes for `aethis-cli`. Human-facing docs live in [README.md](README.md) and on [docs.aethis.ai](https://docs.aethis.ai).

## What this is

The public developer CLI for the Aethis platform — `aethis decide`, `aethis fields`, `aethis explain` for decisions (no auth needed), and `aethis generate` / `aethis test` / `aethis publish` for authoring (API key needed). Published to PyPI as `aethis-cli`.

## Dev loop

```bash
uv sync
uv run aethis --help

# Run against a local aethis-core for integration work:
export AETHIS_BASE_URL=http://localhost:8080
export AETHIS_API_KEY=test
uv run aethis status

# To sign in / mint keys against another server, use a profile (login and
# `account` never save a key minted on an AETHIS_BASE_URL the profile doesn't name):
uv run aethis profile add local --base-url http://localhost:8080   # once
uv run aethis --profile local login

# Against prod (default), use a real key:
uv run aethis login              # browser OAuth → stores ak_live_... at ~/.config/aethis/credentials
```

## Command taxonomy

Decision group (no key needed against public rulesets):

- `aethis decide -b <ruleset|slug> -i '{...}'`
- `aethis fields -b <ruleset|slug>`
- `aethis explain -b <ruleset|slug>`

Project / authoring group (requires `projects:write`):

- `aethis init` (or `aethis init <name>`) — first-run wizard: prompts for a name, runs `aethis login` if not authed, scaffolds `.aethis/` + `aethis.yaml`. As of v0.7.0 this runs auth *before* any filesystem writes so a Ctrl-C during the browser flow doesn't leave a half-scaffolded project.
- `aethis watch` — resume watching a generation job after a poll timeout; starts nothing
- `aethis sections discover --file <path>` — phase 1
- `aethis fields discover --section <id>` / `aethis fields set` — phase 2
- `aethis generate --poll` + `aethis test` + `aethis refine --hint ...` — phase 3 TDD loop
- `aethis publish [--slug my-team/my-ruleset] [--source-targets targets.yaml]` — `--source-targets` resolves the ruleset's citation keys; each entry names exactly one of `url` (public HTTPS, fetched + snapshotted at publish, schema-v1 reference) or `file` (uploaded to the project and cited by `source_id`, schema-v2 artefact reference with an **authenticated** download route). Validation is local-first; file entries dedupe against existing project sources by `sha256` (the engine never dedupes on upload). See [aethis_cli/source_targets.py](aethis_cli/source_targets.py).

Account:

- `aethis login` / `aethis logout` / `aethis status` — `login` is the canonical first-time setup; mints + caches the key in one step.
- `aethis account generate` — mint an *additional* key (rotation, multi-machine, scoped access). For first-time setup use `aethis login`.
- `aethis account keys` / `aethis account revoke <key_id>`

MCP wiring (added v0.5.0):

- `aethis mcp install --target <claude-code|cursor|claude-desktop|windsurf|all>` — writes the MCP server entry into the user's editor config. Idempotent, preserves any other configured servers.
- `aethis mcp uninstall --target <client>` — reverses the install (removes only the `aethis` entry).
- This is the documented install path; the [aethis-mcp](../aethis-mcp/) README's "Manual install" tabs are the fallback for users without `aethis-cli`.

Global flags:

- `--api-key <key>` — overrides the cached credential and the lazy-auth helper (one-shot).
- `--no-prompt` — suppresses lazy-auth's "Open browser to sign in?" prompt (CI / scripts). Combined with no cached key, authenticated commands fail fast with a clean `AuthRequired` error.
- `AETHIS_BASE_URL` env var — staff/dev override for the API host (staging or self-hosted); the global `--base-url` flag sets the same thing for one invocation.
- `AETHIS_API_KEY_ENV` / `AETHIS_ANTHROPIC_KEY_ENV` / `AETHIS_DEEPSEEK_KEY_ENV` — the user's own designation of which env var holds each key (defaults `AETHIS_API_KEY` / `ANTHROPIC_API_KEY` / `DEEPSEEK_API_KEY`).

## Architecture

- [aethis_cli/commands/](aethis_cli/commands/) — one file per command group, Typer-based
- [aethis_cli/config.py](aethis_cli/config.py) — reads/writes `.aethis/state.json` to keep the current `project_id`, last generation job, and published slug between invocations
- All HTTP calls go through [aethis_cli/client.py](aethis_cli/client.py) against the configured `AETHIS_BASE_URL`. No direct Mongo access.

## Gotchas

- **`.aethis/` is the stateful directory.** `aethis.yaml` is the user-edited config; `state.json` is the tool-managed cache of IDs. Don't hand-edit `state.json`.
- **Version bump rule.** Published package — bump `_version.py` + `pyproject.toml` + CHANGELOG on every change. See `../.claude/rules/public-repos.md`.
- **Decision endpoints return `undetermined`, not an error, when fields are missing.** The shell exit code is still 0; parse the JSON decision field rather than relying on the exit code for eligibility-vs-incomplete distinctions.
- **Slug namespace `aethis/*` is reserved.** External tenants will get HTTP 403 with `reason_code: reserved_namespace` if they try `--slug aethis/foo`. Internal use only.
- **`aethis publish` runs tests server-side as a gate.** A green local `aethis test` can still be rejected at publish if the last generation's tests haven't been re-run after edits.
- **A project `aethis.yaml` is untrusted for credentials (v0.44.0).** `config.authorize_credential_server()` is the single decision "may a credential go to this server?": the server is `AETHIS_BASE_URL`/`--base-url` > the active profile's `base_url` > the default, never a project file, and a differing project `base_url` is refused before any request. It is called from `make_authed_client`, `resolve_api_key`, `require_auth_or_login_inline` and (via `project_credential_server`) `status`/`whoami`/`usage` — new credential-bearing code must go through it, not read `ProjectConfig.base_url` directly. `run_browser_login` does not call it: it compares the server with `resolve_credential_base_url` for the target profile and runs `check_save_target`, by design. `resolve_base_url_with_source` (project file allowed) is for no-credential reads only. Key env names come from `_designated_env_name`: a project file's `api_key_env` / `anthropic_key_env` / `deepseek_key_env` is honoured only if default or equal to the user's `AETHIS_*_KEY_ENV`. Every key goes through `auth_helpers.resolve_cached_key` (anonymous profile = no key; `--api-key`; designated env var; stored key) and it refuses an undesignated project `api_key_env`. Only `errors.ProjectNotFound` may be treated as "no project": a project file that exists but is invalid must raise, never fall back. `account`/`login`/`init`/`mcp install` do not read `aethis.yaml` for credentials (`resolve_cached_key(check_project=False)` where they look for a key). Mirrors aethis-mcp 0.19.0; the gate is `tests/test_project_file_trust.py`.
- **Lazy auth is the default** (since v0.6.0). Authenticated commands without a cached key prompt the user inline ("Open browser to sign in? [Y/n]") and retry exactly once on success. The OAuth flow lives in [aethis_cli/commands/login_cmd.py](aethis_cli/commands/login_cmd.py) (`run_browser_login()`); the lazy-auth glue is in [aethis_cli/auth_helpers.py](aethis_cli/auth_helpers.py). When extending, reuse `require_auth_or_login_inline()` instead of re-implementing the prompt; honour `--no-prompt` and the `AethisClient.on_auth_required` hook so 401-refresh-and-retry stays consistent.

## See also

- Workspace operational index: [../docs/OPERATIONAL_INDEX.md](../docs/OPERATIONAL_INDEX.md)
- Public docs: [docs.aethis.ai](https://docs.aethis.ai)
- Recipes for the three standard flows: [docs.aethis.ai/recipes](https://docs.aethis.ai/recipes/evaluate-a-case)
