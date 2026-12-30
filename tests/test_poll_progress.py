"""The poll animation is for a person at a terminal, and can be turned off.

Redrawing a spinner into a captured stream writes tens of kilobytes of escape
sequences with no newlines, which buries the outcome.
"""

from __future__ import annotations

import io
import sys
from unittest import mock

import pytest
from rich.console import Console
from typer.testing import CliRunner

from aethis_cli.commands import generate_cmd
from aethis_cli.main import app


class _Stream(io.StringIO):
    def __init__(self, tty: bool):
        super().__init__()
        self._tty = tty

    def isatty(self) -> bool:
        return self._tty


def _poll(monkeypatch, tmp_path, *, tty: bool, **kwargs) -> str:
    stream = _Stream(tty)
    monkeypatch.setattr(sys, "stdout", stream)
    # force_terminal is what FORCE_COLOR does: rich animates although stdout
    # is not a terminal.
    console = Console(file=stream, force_terminal=True)
    monkeypatch.setattr(generate_cmd, "console", console)
    monkeypatch.setattr(generate_cmd.time, "sleep", lambda _: None)
    client = mock.Mock()
    client.get_status.side_effect = [
        {"job": {"status": "running", "progress_percent": 50}},
        {"job": {"status": "failed", "error_message": "boom"}},
    ]
    outcome = generate_cmd._poll_until_done(client, "proj_1", tmp_path, timeout=30, **kwargs)
    assert outcome.status == "failed"
    return stream.getvalue()


@pytest.mark.parametrize(
    "tty, kwargs, animated",
    [
        (True, {}, True),
        (False, {}, False),
        (True, {"no_progress": True}, False),
    ],
)
def test_the_animation_needs_a_terminal_and_no_flag(monkeypatch, tmp_path, tty, kwargs, animated):
    output = _poll(monkeypatch, tmp_path, tty=tty, **kwargs)

    assert ("Generating ruleset" in output or "running" in output) is animated
    assert "boom" in output, "the outcome is printed either way"


@pytest.mark.parametrize("command", [["generate"], ["refine", "--hint", "a hint"]])
@pytest.mark.parametrize("flag, expected", [([], False), (["--no-progress"], True)])
def test_the_flag_reaches_the_poll(monkeypatch, command, flag, expected):
    seen = {}
    target = "aethis_cli.commands.generate_cmd._run_generate"
    if command[0] == "refine":
        target = "aethis_cli.commands.refine_cmd._run_generate"
    monkeypatch.setattr(target, lambda **kwargs: seen.update(kwargs))

    result = CliRunner().invoke(app, [*command, *flag])

    assert result.exit_code == 0, result.output
    assert seen["no_progress"] is expected
