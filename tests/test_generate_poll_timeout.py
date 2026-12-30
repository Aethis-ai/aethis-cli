"""A poll that stops watching is not a failed generation (#128).

The job carries on server-side after the client's deadline, so the ending needs
its own exit code and the commands that pick the result up.
"""

from __future__ import annotations

import inspect

import pytest
import typer

from aethis_cli.commands import generate_cmd
from aethis_cli.commands.refine_cmd import refine
from tests.test_generate_failure_reporting import _engine, _flat, _project, _wire


def _clock(monkeypatch):
    """Each reading advances 3s, so a short deadline allows a few instant polls."""
    now = {"t": 0.0}

    def monotonic():
        now["t"] += 3.0
        return now["t"]

    monkeypatch.setattr(generate_cmd.time, "monotonic", monotonic)
    monkeypatch.setattr(generate_cmd.time, "sleep", lambda _: None)


def _timed_out(tmp_path, monkeypatch, capsys, job, **kwargs):
    _project(tmp_path)
    client = _engine({"job": job})
    _wire(monkeypatch, tmp_path, client)
    _clock(monkeypatch)
    with pytest.raises(typer.Exit) as exc:
        generate_cmd._run_generate(project_id="proj_abc", poll=True, timeout=10, **kwargs)
    client.publish.assert_not_called()
    return exc.value.exit_code, _flat(capsys)


def test_a_timeout_has_its_own_exit_code_and_says_how_to_finish(tmp_path, monkeypatch, capsys):
    code, out = _timed_out(tmp_path, monkeypatch, capsys, {"status": "running", "progress_percent": 20})

    assert code == 5
    assert "last reported status: running" in out
    assert "has not been reported as failed" in out
    assert "aethis status -p proj_abc" in out
    assert "aethis publish -p proj_abc" in out


def test_a_timeout_under_no_publish_does_not_tell_you_to_publish(tmp_path, monkeypatch, capsys):
    code, out = _timed_out(tmp_path, monkeypatch, capsys, {"status": "running"}, no_publish=True)

    assert code == 5
    assert "aethis status -p proj_abc" in out
    assert "aethis publish" not in out


def test_a_failed_job_still_exits_one(tmp_path, monkeypatch, capsys):
    code, _ = _timed_out(tmp_path, monkeypatch, capsys, {"status": "failed", "error_message": "boom"})

    assert code == 1


@pytest.mark.parametrize("command", [generate_cmd.generate, refine])
def test_the_default_deadline_covers_ordinary_long_runs(command):
    """Ordinary generations have taken 660s and 926s, past the old 600s."""
    assert inspect.signature(command).parameters["timeout"].default.default == 1800
