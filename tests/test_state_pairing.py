"""`.aethis/state.json` must not silently pair values from different runs or projects."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from typer.testing import CliRunner

from aethis_cli.commands.generate_cmd import _poll_until_done, _report_hidden_on_server, _upload_sources
from aethis_cli.config import read_state, write_state
from aethis_cli.main import app


def test_successful_poll_records_which_job_produced_the_ruleset(tmp_path: Path) -> None:
    client = MagicMock()
    client.get_status.return_value = {"job": {"status": "success", "result_ruleset_id": "rs:new"}}

    _poll_until_done(client, "proj_a", tmp_path, no_publish=True, job_id="job_2")

    assert read_state(tmp_path)["ruleset_job_id"] == "job_2"


@pytest.mark.parametrize(
    ("state", "warns"),
    [
        ({"ruleset_id": "rs:old", "ruleset_job_id": "job_1", "job_id": "job_2"}, True),
        ({"ruleset_id": "rs:new", "ruleset_job_id": "job_2", "job_id": "job_2"}, False),
        # Written by an older CLI: the producing job is unknown, so say nothing.
        ({"ruleset_id": "rs:old", "job_id": "job_2"}, False),
    ],
)
def test_recorded_ruleset_warns_only_on_a_known_mismatch(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], state: dict, warns: bool
) -> None:
    from aethis_cli.config import recorded_ruleset_id

    write_state(tmp_path, state)

    assert recorded_ruleset_id(tmp_path) == state["ruleset_id"]

    captured = capsys.readouterr()
    assert captured.out == ""  # never pollutes --output json
    assert ("job_2" in captured.err) is warns


@pytest.mark.parametrize(
    "argv",
    [["decide", "-i", "{}"], ["explain"], ["fields"], ["fields", "pull"], ["status"]],
)
def test_commands_defaulting_to_the_recorded_ruleset_warn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    (tmp_path / "aethis.yaml").write_text("project: demo\n")
    write_state(tmp_path, {"ruleset_id": "rs:old", "ruleset_job_id": "job_1", "job_id": "job_2"})
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("AETHIS_API_KEY", "test")
    monkeypatch.setenv("AETHIS_BASE_URL", "http://127.0.0.1:1")

    result = CliRunner().invoke(app, argv)

    assert "job_2" in result.stderr


def test_switching_project_keeps_the_hidden_file_notice(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "a.md").write_text("text")
    client = MagicMock()
    client.upload_sources.return_value = {"new": 1, "reused": 0}
    client.list_sources.return_value = {"sources": []}
    # A release before 0.57.0 uploaded a file from a hidden folder to proj_a.
    write_state(tmp_path, {"project_id": "proj_a", "uploaded_sources": {".git/config": 1}})

    _upload_sources(client, "proj_b", tmp_path)

    client.peek_sources.return_value = {"sources": [{"filename": "config", "source_id": "s0", "status": "active"}]}
    capsys.readouterr()
    _report_hidden_on_server(client, "proj_a", tmp_path)
    assert ".git/config" in capsys.readouterr().out


@pytest.mark.parametrize("legacy", [False, True])
def test_upload_ledger_does_not_carry_over_to_another_project(tmp_path: Path, legacy: bool) -> None:
    (tmp_path / "sources").mkdir()
    (tmp_path / "sources" / "a.md").write_text("text")
    client = MagicMock()
    client.list_sources.return_value = {"sources": []}
    client.upload_sources.return_value = {"new": 1, "reused": 0, "sources": [{"source_id": "s1"}]}

    write_state(tmp_path, {"project_id": "proj_a"})
    _upload_sources(client, "proj_a", tmp_path)
    if legacy:  # a ledger written by an older CLI has no owner recorded
        state = read_state(tmp_path)
        state.pop("uploaded_sources_project", None)
        (tmp_path / ".aethis" / "state.json").write_text(json.dumps(state))
    _upload_sources(client, "proj_a", tmp_path)
    assert client.upload_sources.call_count == 1

    _upload_sources(client, "proj_b", tmp_path)

    assert client.upload_sources.call_count == 2
    assert client.upload_sources.call_args.args[0] == "proj_b"
