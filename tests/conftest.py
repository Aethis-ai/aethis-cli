"""Shared fixtures for aethis-cli tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# Either one makes Rich and Typer add style codes to captured output, inside the
# phrases tests match. Cleared here, at import, because consoles are created when
# ``aethis_cli`` is first imported, before any fixture or hook could run.
for _name in ("FORCE_COLOR", "TTY_COMPATIBLE"):
    os.environ.pop(_name, None)


@pytest.fixture(autouse=True)
def _reset_render_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force table-mode default + reset RenderOpts between tests.

    Two things to defend against:

    1. ``CliRunner.invoke`` swaps stdout for a StringIO buffer, so
       ``sys.stdout.isatty()`` returns False — which would trigger the
       new pipe-friendly JSON autodetect and break every existing test
       that asserts on table output. Force ``_stdout_is_tty`` to True
       so commands behave the way humans see them on a real terminal.
    2. ``--output``, ``--json``, ``--jq`` are set on a module-level
       singleton (``render.RUNTIME``); without a reset, one test's flags
       leak into the next.

    Tests that specifically want to exercise piped-JSON behaviour can
    monkeypatch ``_stdout_is_tty`` back to ``False`` inside the test.
    """
    from aethis_cli import render

    monkeypatch.setattr("aethis_cli.render._stdout_is_tty", lambda: True)
    render.RUNTIME.reset()
    yield
    render.RUNTIME.reset()


@pytest.fixture(autouse=True)
def _reset_cli_runtime() -> None:
    """``--api-key`` / ``--base-url`` / ``--profile`` / ``--no-prompt`` live on a module-level
    singleton that the root callback overwrites. A test that invokes the CLI with one of them
    would otherwise leak it into whichever test happens to run next (order-dependent failures).
    """
    from aethis_cli.auth_helpers import RUNTIME

    def reset() -> None:
        RUNTIME.no_prompt = False
        RUNTIME.api_key_override = None
        RUNTIME.base_url_override = None
        RUNTIME.profile_override = None

    reset()
    yield
    reset()


@pytest.fixture
def tmp_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Create a minimal valid aethis project in a temp dir.

    The project file names a non-default server, so the fixture also confirms it
    the way a user must (``AETHIS_BASE_URL``): a credential is never sent to a
    server only a project file chose. ``tests/test_project_file_trust.py`` covers
    the unconfirmed case.
    """
    monkeypatch.setenv("AETHIS_BASE_URL", "https://test.local")
    (tmp_path / "aethis.yaml").write_text(
        "project: test-policy\napi_key_env: AETHIS_API_KEY\nbase_url: https://test.local\n"
    )
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "policy.md").write_text("# Test Policy\nAll applicants must be over 18.")
    (tmp_path / "guidance").mkdir()
    (tmp_path / "guidance" / "hints.yaml").write_text("hints:\n  - Age must be 18 or over\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "scenarios.yaml").write_text(
        "tests:\n"
        "  - name: eligible\n"
        "    inputs: {age: 25}\n"
        "    expect: {outcome: eligible}\n"
        "  - name: not eligible\n"
        "    inputs: {age: 10}\n"
        "    expect: {outcome: not_eligible}\n"
    )
    return tmp_path
