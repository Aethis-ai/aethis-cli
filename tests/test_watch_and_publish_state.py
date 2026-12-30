"""After a poll timeout: resume watching, and keep `.aethis/state.json` true (#199)."""

from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from aethis_cli.commands import generate_cmd, publish_cmd
from aethis_cli.config import read_state, write_state
from aethis_cli.main import app
from tests.test_generate_failure_reporting import _engine, _project, _wire
from tests.test_generate_poll_timeout import _clock


def _job(status, job_id="job_1", **extra):
    return {"job": {"job_id": job_id, "status": status, **extra}}


def _watch(tmp_path, monkeypatch, payload, *args, state=None, status="draft"):
    _project(tmp_path)
    client = _engine(payload)
    client.publish.return_value = {"ruleset_id": "rs:new"}
    client.list_rulesets.return_value = [{"ruleset_id": "rs:new", "status": status}]
    _wire(monkeypatch, tmp_path, client)
    _clock(monkeypatch)
    write_state(tmp_path, {"project_id": "proj_abc", "job_id": "job_1", "ruleset_id": "rs:old", **(state or {})})
    result = CliRunner().invoke(app, ["watch", *args])
    return result, client


def _run_record(publish=True, digest=None, job_id="job_1"):
    return {"run": {"job_id": job_id, "publish": publish, "bundle_contract_digest": digest}}


@pytest.mark.parametrize("publish", [True, False])
def test_watch_finishes_the_run_the_way_it_was_started(tmp_path, monkeypatch, publish):
    done = _job("success", result_ruleset_id="rs:new")

    result, client = _watch(tmp_path, monkeypatch, done, state=_run_record(publish=publish))

    assert result.exit_code == 0, result.output
    assert client.publish.called is publish
    state = read_state(tmp_path)
    assert (state["ruleset_id"], state["ruleset_job_id"]) == ("rs:new", "job_1")
    client.generate.assert_not_called()


@pytest.mark.parametrize(("args", "publishes"), [((), False), (("--publish",), True)])
def test_watch_publishes_a_run_it_has_no_record_of_only_when_asked(tmp_path, monkeypatch, args, publishes):
    done = _job("success", result_ruleset_id="rs:new")

    result, client = _watch(tmp_path, monkeypatch, done, *args, state=_run_record(job_id="job_0"))

    assert result.exit_code == 0, result.output
    assert client.publish.called is publishes


def test_watch_refuses_another_runs_job_unless_named(tmp_path, monkeypatch):
    other = _job("success", job_id="job_2", result_ruleset_id="rs:other")

    result, client = _watch(tmp_path, monkeypatch, other, state=_run_record())

    assert result.exit_code == 1
    assert "--job-id job_2" in result.output
    client.publish.assert_not_called()
    assert read_state(tmp_path)["ruleset_id"] == "rs:old"

    result, client = _watch(tmp_path, monkeypatch, other, "--job-id", "job_2", state=_run_record())

    assert result.exit_code == 0, result.output
    client.publish.assert_not_called()
    assert read_state(tmp_path)["ruleset_job_id"] == "job_2"


def test_watch_keeps_the_bundle_contract_check(tmp_path, monkeypatch):
    done = _job("success", result_ruleset_id="rs:new", bundle_contract_digest="sha256:other")

    result, client = _watch(tmp_path, monkeypatch, done, state=_run_record(digest="sha256:mine"))

    assert result.exit_code == 1
    client.publish.assert_not_called()


def test_watch_that_times_out_exits_five_and_can_be_repeated(tmp_path, monkeypatch):
    result, _ = _watch(tmp_path, monkeypatch, _job("running"), "--timeout", "10", state=_run_record())

    assert result.exit_code == 5
    assert "aethis watch -p proj_abc" in result.output


@pytest.mark.parametrize("no_publish", [True, False])
def test_generate_records_how_its_run_should_finish(tmp_path, monkeypatch, no_publish):
    _project(tmp_path)
    _wire(monkeypatch, tmp_path, _engine(_job("running")))

    generate_cmd._run_generate(project_id="proj_abc", poll=False, timeout=10, no_publish=no_publish)

    assert read_state(tmp_path)["run"] == {
        "job_id": "job_1",
        "publish": not no_publish,
        "bundle_contract_digest": None,
    }


def _done(**extra):
    return {**_job("success", result_ruleset_id="rs:new"), **extra}


def test_watch_after_a_published_run_does_not_publish_again(tmp_path, monkeypatch):
    _project(tmp_path)
    client = _engine(_done())
    client.publish.return_value = {"ruleset_id": "rs:new"}
    # The server still reading "draft" must not matter: this directory published it.
    client.list_rulesets.return_value = [{"ruleset_id": "rs:new", "status": "draft"}]
    _wire(monkeypatch, tmp_path, client)
    generate_cmd._run_generate(project_id="proj_abc", poll=True, timeout=30)

    for args in (["watch"], ["watch", "--publish"]):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 0, result.output
        assert "already published" in result.output

    assert client.publish.call_count == 1


def test_watch_after_aethis_publish_does_not_publish_again(tmp_path, monkeypatch):
    _publish(tmp_path, monkeypatch, {"project_id": "proj_abc", "job_id": "job_1", **_run_record()})

    result, client = _watch(tmp_path, monkeypatch, _done(), state=read_state(tmp_path))

    assert result.exit_code == 0, result.output
    client.publish.assert_not_called()


@pytest.mark.parametrize("status", ["active", "deprecated", "archived"])
def test_watch_does_not_repeat_a_publish_made_elsewhere(tmp_path, monkeypatch, status):
    result, client = _watch(tmp_path, monkeypatch, _done(), "--publish", state=_run_record(), status=status)

    assert result.exit_code == 0, result.output
    client.publish.assert_not_called()


def test_watch_does_not_publish_when_a_later_ruleset_is_the_latest(tmp_path, monkeypatch):
    result, client = _watch(tmp_path, monkeypatch, _done(latest_ruleset_id="rs:later"), state=_run_record())

    assert result.exit_code == 0, result.output
    client.publish.assert_not_called()


def test_watch_does_not_publish_when_it_cannot_check(tmp_path, monkeypatch):
    _project(tmp_path)
    client = _engine(_done())
    client.list_rulesets.side_effect = httpx.ConnectError("down")
    _wire(monkeypatch, tmp_path, client)
    write_state(tmp_path, {"project_id": "proj_abc", "job_id": "job_1", **_run_record()})

    result = CliRunner().invoke(app, ["watch"])

    assert result.exit_code == 0, result.output
    client.publish.assert_not_called()


def test_watch_refuses_another_project_and_leaves_the_directory_alone(tmp_path, monkeypatch):
    before = {"project_id": "proj_abc", "job_id": "job_1", "ruleset_id": "rs:old"}

    result, client = _watch(tmp_path, monkeypatch, _done(), "-p", "proj_other", state=before)

    assert result.exit_code == 1
    assert read_state(tmp_path) == before
    client.get_status.assert_not_called()


def _publish(tmp_path, monkeypatch, state, *args):
    write_state(tmp_path, state)
    client = _engine({})
    client.run_tests.return_value = {"passed": 1, "failed": 0, "errors": 0, "total": 1}
    client.publish.return_value = {"ruleset_id": "rs:new"}
    cfg = SimpleNamespace(
        config_path=tmp_path, base_url="http://engine.test", project_id=state.get("project_id"), display_name=None
    )
    monkeypatch.setattr(publish_cmd, "load_project_config", lambda: cfg)
    monkeypatch.setattr(publish_cmd, "resolve_api_key", lambda _cfg: "ak")
    monkeypatch.setattr(publish_cmd, "make_authed_client", lambda *_a, **_k: client)
    result = CliRunner().invoke(app, ["publish", *args])
    assert result.exit_code == 0, result.output
    return read_state(tmp_path)


@pytest.mark.parametrize(
    ("prior", "producer"),
    [
        # Another ruleset: which job produced the published one is not known.
        ("rs:old", None),
        # The same ruleset: what is known about it stays.
        ("rs:new", "job_1"),
    ],
)
def test_publish_records_the_published_ruleset(tmp_path, monkeypatch, prior, producer):
    state = _publish(
        tmp_path,
        monkeypatch,
        {"project_id": "proj_abc", "job_id": "job_2", "ruleset_id": prior, "ruleset_job_id": "job_1"},
    )

    assert (state["ruleset_id"], state["ruleset_job_id"]) == ("rs:new", producer)


@pytest.mark.parametrize("recorded", [{"project_id": "proj_abc"}, {}])
def test_publishing_another_project_leaves_this_directorys_ruleset(tmp_path, monkeypatch, recorded):
    state = _publish(tmp_path, monkeypatch, {**recorded, "ruleset_id": "rs:old"}, "-p", "proj_other")

    assert state["ruleset_id"] == "rs:old"
