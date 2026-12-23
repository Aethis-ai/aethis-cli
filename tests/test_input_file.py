"""`--input @file` reads field values from a file on both decide commands."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from aethis_cli.main import app

RESULT = {"decision": "eligible", "fields_provided": 1, "fields_evaluated": 1}
COMMANDS = [
    (["decide", "-b", "aethis/example-rules"], "aethis_cli.commands.decide_cmd.load_client_or_anon", "decide"),
    (
        ["rulebooks", "decide", "aethis/example-book"],
        "aethis_cli.commands.rulebooks_cmd.load_client_or_fallback",
        "decide_rulebook",
    ),
]


def _invoke(command, reference):
    args, loader, method = command
    client = MagicMock()
    getattr(client, method).return_value = RESULT
    with patch(loader, return_value=(MagicMock(), client)):
        result = CliRunner().invoke(app, [*args, "-i", reference])
    return result, getattr(client, method)


@pytest.mark.parametrize("command", COMMANDS, ids=["ruleset", "rulebook"])
def test_at_path_sends_the_file_contents(command, tmp_path):
    values = {"space.crew.age": 34, "space.crew.species": "Human"}
    path = tmp_path / "inputs.json"
    path.write_text(json.dumps(values))
    result, decide = _invoke(command, f"@{path}")
    assert result.exit_code == 0, result.output
    assert decide.call_args.args[1] == values


@pytest.mark.parametrize("command", COMMANDS, ids=["ruleset", "rulebook"])
def test_a_yaml_file_works_and_its_dates_are_sent_as_iso_text(command, tmp_path):
    path = tmp_path / "inputs.yaml"
    path.write_text("travel.applicant.date_of_birth: 1950-01-01\n")
    result, decide = _invoke(command, f"@{path}")
    assert result.exit_code == 0, result.output
    assert decide.call_args.args[1] == {"travel.applicant.date_of_birth": "1950-01-01"}


@pytest.mark.parametrize("command", COMMANDS, ids=["ruleset", "rulebook"])
@pytest.mark.parametrize("content", [None, "{not json", "[1, 2]"], ids=["missing", "malformed", "not-an-object"])
def test_an_unusable_file_is_a_clear_error_and_nothing_is_sent(command, content, tmp_path):
    path = tmp_path / "inputs.json"
    if content is not None:
        path.write_text(content)
    result, decide = _invoke(command, f"@{path}")
    assert result.exit_code in (1, 2)
    assert isinstance(result.exception, SystemExit)
    decide.assert_not_called()
