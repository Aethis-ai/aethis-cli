"""What `aethis generate` sends from `sources/`, and what a fresh scaffold does."""

from __future__ import annotations

import re
from unittest.mock import MagicMock

import pytest
import typer
import yaml

from aethis_cli.commands import generate_cmd, init_cmd
from aethis_cli.config import write_state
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


def test_a_hidden_file_on_the_server_is_reported_on_every_run_until_it_is_gone(project, capsys):
    write_state(project, {"uploaded_sources": {".env": 1, ".git/config": 1}})
    client = _engine(SUCCESS)
    client.list_sources.return_value = {
        "sources": [
            {"source_id": "src_env", "filename": ".env", "status": "active", "included_in_generation": True},
            {"source_id": "src_git", "filename": "config", "status": "active", "included_in_generation": True},
        ]
    }
    for _run in range(2):  # the second run has nothing new to upload
        generate_cmd._upload_sources(client, "proj_1", project)
        out = _flat(capsys)
        assert "to project proj_1, and they are still there: sources/.env, sources/.git/config." in out
        assert "replace that secret now" in out
        assert "cannot be deleted with the CLI or the API" in out
        assert "still reads src_env." in out

    # Kept out of generation, but still stored: the first warning stays.
    client.list_sources.return_value = {
        "sources": [{"source_id": "src_env", "filename": ".env", "status": "reference_only"}]
    }
    generate_cmd._upload_sources(client, "proj_1", project)
    out = _flat(capsys)
    assert "still there: sources/.env." in out
    assert "still reads" not in out

    client.list_sources.return_value = {"sources": []}
    generate_cmd._upload_sources(client, "proj_1", project)
    assert "still there" not in _flat(capsys)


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
