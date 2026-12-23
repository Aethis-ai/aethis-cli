"""What `aethis generate` sends from `sources/`, and what a fresh scaffold does."""

from __future__ import annotations

import re
from unittest.mock import MagicMock

import httpx
import pytest
import typer
import yaml
from typer.testing import CliRunner

from aethis_cli.client import AethisClient
from aethis_cli.commands import fields_cmd, generate_cmd, init_cmd
from aethis_cli.config import write_state
from aethis_cli.main import app
from tests.test_generate_no_publish import SUCCESS, _engine, _wire


def _flat(capsys) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out))


def _sent(client) -> set[str]:
    return {path.name for call in client.upload_sources.call_args_list for path in call.args[1]}


@pytest.fixture
def project(tmp_path):
    sources = tmp_path / "project" / "sources"
    sources.mkdir(parents=True)
    (sources / "policy.md").write_text("the policy")
    return sources.parent


def test_hidden_files_and_folders_are_never_uploaded(project, capsys):
    sources = project / "sources"
    (sources / ".env").write_text("SECRET=1")
    (sources / ".git").mkdir()
    (sources / ".git" / "config").write_text("x")
    (sources / "annex").mkdir()
    (sources / "annex" / ".env.local").write_text("SECRET=1")
    (sources / "annex" / "table.md").write_text("table")
    (sources / "settings.txt").symlink_to(sources / ".env")
    client = _engine(SUCCESS)

    generate_cmd._upload_sources(client, "proj_1", project)

    assert _sent(client) == {"policy.md", "table.md"}
    out = _flat(capsys)
    for name in (".env", ".git", "annex/.env.local"):
        assert f"Not uploading sources/{name}: hidden" in out
    assert "Not uploading sources/settings.txt: the link points to a hidden file" in out
    assert ".git/config" not in out


def test_the_names_are_printed_before_the_upload(project, capsys):
    client = _engine(SUCCESS)
    seen = {}

    def upload(_pid, _paths):
        seen["output"] = _flat(capsys)
        return {"new": 1, "reused": 0}

    client.upload_sources.side_effect = upload
    generate_cmd._upload_sources(client, "proj_1", project)
    assert "Uploading 1 source file(s): sources/policy.md" in seen["output"]


def test_a_skipped_link_is_named_with_its_reason(project, tmp_path, capsys):
    sources = project / "sources"
    outside = tmp_path / "outside.md"
    outside.write_text("outside")
    (tmp_path / "shared").mkdir()
    (sources / "outside.md").symlink_to(outside)
    (sources / "shared").symlink_to(tmp_path / "shared")
    (sources / "gone.md").symlink_to(tmp_path / "missing.md")
    (sources / "copy.md").symlink_to(sources / "policy.md")
    client = _engine(SUCCESS)

    generate_cmd._upload_sources(client, "proj_1", project)

    # A link to another source is allowed; the pair is one document, sent once.
    assert _sent(client) == {"copy.md"}
    out = _flat(capsys)
    assert "Not uploading sources/copy.md" not in out
    assert "Not uploading sources/outside.md: the link points outside sources/" in out
    assert "Not uploading sources/shared: the link points outside sources/" in out
    assert "Not uploading sources/gone.md: the link is broken" in out


def _listed(source_id, filename, read=True):
    return {"source_id": source_id, "filename": filename, "included_in_generation": read}


def _report(client, project, capsys) -> str:
    generate_cmd._report_hidden_on_server(client, "proj_1", project)
    return _flat(capsys)


def test_hidden_files_on_the_server_are_named_with_their_ids(project, capsys):
    write_state(project, {"uploaded_sources": {".env": 1, ".aws/credentials": 1, ".git/config": 1, "config": 1}})
    client = MagicMock()
    client.peek_sources.return_value = {
        "sources": [
            _listed("src_policy", "policy.md"),
            _listed("src_env", ".env", read=False),
            _listed("src_aws", "credentials"),
            _listed("src_git", "config"),
        ]
    }
    out = _report(client, project, capsys)
    assert "src_policy" not in out
    assert "sources/.env (src_env): not read by rule generation" in out
    assert "sources/.aws/credentials (src_aws): read by rule generation" in out
    assert "sources/.git/config or a visible file of the same name (src_git)" in out
    assert "replace that secret now" in out
    assert "cannot be deleted with the CLI or the API" in out
    assert "'aethis fields discover' sends every file in the project to the model" in out

    client.peek_sources.return_value = {"sources": [_listed("src_policy", "policy.md")]}
    assert _report(client, project, capsys) == ""


def test_names_that_look_secret_are_listed_first(project, capsys):
    secret = [".env", ".env.local", "credentials", "server.key"]
    write_state(project, {"uploaded_sources": {f".x/{name}": 1 for name in secret}})
    client = MagicMock()
    client.peek_sources.return_value = {
        "sources": [_listed(f"src_{i}", f".cache{i}") for i in range(30)]
        + [_listed(f"id_{name}", name, read=False) for name in secret]
    }
    out = _report(client, project, capsys)
    for name in secret:
        assert 0 <= out.index(f"id_{name}") < out.index("src_")
    assert "and 14 more" in out


def _raising(error):
    def answer(_request):
        raise error

    return answer


@pytest.mark.parametrize(
    "answer",
    [_raising(error) for error in (AttributeError(), PermissionError(), RecursionError(), httpx.ReadTimeout("slow"))]
    + [
        lambda _r, status=status, body=body: httpx.Response(status, text=body)
        for status, body in [
            (401, "{}"),
            (403, '"no"'),
            (429, "[]"),
            (500, "null"),
            (200, "<html>"),
            (200, "null"),
            (200, '{"sources": 5}'),
            (200, '{"sources": [{"filename": ["x"]}]}'),
            (200, "[" * 200_000),
        ]
    ],
)
@pytest.mark.parametrize("command", [["generate"], ["fields", "discover"]])
def test_a_failed_check_never_fails_the_command(project, monkeypatch, command, answer):
    write_state(project, {"uploaded_sources": {".env": 1}})
    client = _engine(SUCCESS)
    client.discover_fields.return_value = {"fields": []}
    real = AethisClient("ak", "http://engine.test", on_auth_required=lambda **_k: pytest.fail("started a sign-in"))
    seen = []

    def respond(request):
        seen.append(request.extensions["timeout"]["read"])
        return answer(request)

    real._client = httpx.Client(base_url="http://engine.test", transport=httpx.MockTransport(respond))
    client.peek_sources = real.peek_sources
    _wire(monkeypatch, project, client)
    for name in ("load_project_config", "resolve_api_key", "resolve_anthropic_key", "make_authed_client"):
        monkeypatch.setattr(fields_cmd, name, getattr(generate_cmd, name))

    result = CliRunner().invoke(app, command)

    assert result.exit_code == 0, result.output
    assert seen == [5.0]
    assert (client.generate if command == ["generate"] else client.discover_fields).call_count == 1
    assert "Could not check for hidden files" in re.sub(r"\s+", " ", result.output)


def test_the_check_runs_after_the_job_is_queued_and_before_the_wait(project, monkeypatch):
    client = _engine(SUCCESS)
    _wire(monkeypatch, project, client)
    generate_cmd._run_generate(project_id="proj_1", poll=True, timeout=30)
    calls = [call[0] for call in client.mock_calls]
    assert calls.index("generate") < calls.index("peek_sources") < calls.index("get_status")


def test_an_interrupt_during_the_check_is_not_swallowed(project):
    client = MagicMock()
    client.peek_sources.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        generate_cmd._report_hidden_on_server(client, "proj_1", project)


def test_a_very_long_name_is_shortened_when_printed():
    printed = generate_cmd._printable_source("a" * 5000 + ".env")
    assert len(printed) < 140
    assert printed.endswith(".env")


def test_a_sources_folder_that_is_itself_a_link_is_not_followed(project, tmp_path, monkeypatch, capsys):
    (project / "sources").rename(tmp_path / "elsewhere")
    (project / "sources").symlink_to(tmp_path / "elsewhere")
    client = _engine(SUCCESS)
    _wire(monkeypatch, project, client)
    with pytest.raises(typer.Exit):
        generate_cmd._run_generate(project_id="proj_1", poll=False, timeout=30)
    client.upload_sources.assert_not_called()
    assert "Not uploading sources/: the folder is itself a link" in _flat(capsys)


def test_generate_stops_when_only_hidden_files_are_present(project, monkeypatch, capsys):
    (project / "sources" / "policy.md").rename(project / "sources" / ".policy.md")
    client = _engine(SUCCESS)
    _wire(monkeypatch, project, client)
    with pytest.raises(typer.Exit):
        generate_cmd._run_generate(project_id="proj_1", poll=False, timeout=30)
    client.upload_sources.assert_not_called()
    assert "Not uploading sources/.policy.md: hidden" in _flat(capsys)


@pytest.fixture
def scaffold(tmp_path):
    proj = tmp_path / "demo"
    proj.mkdir()
    init_cmd._scaffold_ruleset(proj, "demo")
    (proj / "sources" / "policy.md").write_text("the policy")
    return proj


def test_generate_runs_on_an_untouched_scaffold(scaffold, monkeypatch):
    client = _engine(SUCCESS)
    client.supports_bundle_contract.return_value = False
    _wire(monkeypatch, scaffold, client)
    generate_cmd._run_generate(project_id="proj_1", poll=False, timeout=30)
    client.generate.assert_called_once()
    client.add_guidance.assert_not_called()


@pytest.mark.parametrize("hints", ["hints: some text\n", "- a\n", "hints: [3]\n"])
def test_a_malformed_hints_file_stops_before_any_project_write(scaffold, monkeypatch, hints):
    (scaffold / "guidance" / "hints.yaml").write_text(hints)
    client = _engine(SUCCESS)
    _wire(monkeypatch, scaffold, client)
    with pytest.raises(typer.Exit):
        generate_cmd._run_generate(project_id="proj_1", poll=False, timeout=30)
    client.upload_sources.assert_not_called()
    client.add_guidance.assert_not_called()


def _uncomment(template: str) -> str:
    return template.replace("  # ", "  ")


def test_the_scaffolded_test_example_works_once_uncommented(scaffold):
    path = scaffold / "tests" / "scenarios.yaml"
    path.write_text(_uncomment(path.read_text()))
    contract, _origin = generate_cmd._load_scenarios_contract(scaffold)
    (case,) = contract["test_cases"]
    assert case["field_values"] == {"applicant.age": 35}
    assert case["expected_outcome"] == "eligible"


def test_doubled_braces_are_a_clear_error(scaffold):
    path = scaffold / "tests" / "scenarios.yaml"
    path.write_text("tests:\n  - name: a\n    inputs: {{applicant.age: 35}}\n    expect: {outcome: eligible}\n")
    with pytest.raises(generate_cmd.AcceptanceContractError, match="line 3.*doubled braces"):
        generate_cmd._load_scenarios_contract(scaffold)


def test_the_scaffold_parses(scaffold):
    for name in ("guidance/hints.yaml", "fields/fields.yaml", "tests/scenarios.yaml", "aethis.yaml"):
        assert isinstance(yaml.safe_load((scaffold / name).read_text()), dict)
    assert isinstance(_engine(SUCCESS), MagicMock)
