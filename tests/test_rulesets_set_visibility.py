"""`aethis rulesets set-visibility` makes a published ruleset public or private.

Publishing into a rulebook leaves the ruleset private, so anonymous `decide`
does not work until its visibility is changed (#77).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from aethis_cli.client import AethisClient
from aethis_cli.errors import AethisAPIError
from aethis_cli.main import app


def _invoke(client, args, **kwargs):
    with patch("aethis_cli.client.AethisClient", return_value=client):
        return CliRunner().invoke(app, ["rulesets", "set-visibility", *args], **kwargs)


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AETHIS_API_KEY", "ak_test")
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("AETHIS_NONINTERACTIVE", raising=False)
    mock = MagicMock()
    mock.set_ruleset_visibility.return_value = {"visibility": "public", "previous_visibility": "private"}
    return mock


def test_public_with_yes(client):
    result = _invoke(client, ["a:1", "public", "--yes"])
    assert result.exit_code == 0, result.output
    client.set_ruleset_visibility.assert_called_once_with("a:1", "public")
    assert "public (was: private)" in result.output


def test_public_asks_first_and_declining_changes_nothing(client):
    result = _invoke(client, ["a:1", "public"], input="n\n")
    assert result.exit_code != 0
    client.set_ruleset_visibility.assert_not_called()


def test_private_does_not_ask(client):
    client.set_ruleset_visibility.return_value = {"visibility": "private", "previous_visibility": "public"}
    result = _invoke(client, ["a:1", "private"])
    assert result.exit_code == 0, result.output
    client.set_ruleset_visibility.assert_called_once_with("a:1", "private")


@pytest.mark.parametrize(
    "args", [["a:1", "open", "--yes"], ["proj_abc", "public", "--yes"], ["ns/name", "public", "--yes"]]
)
def test_bad_arguments_send_nothing(client, args):
    result = _invoke(client, args)
    assert result.exit_code != 0
    client.set_ruleset_visibility.assert_not_called()


def test_client_sends_patch(monkeypatch):
    sent = []
    monkeypatch.setattr(AethisClient, "_request", lambda self, *a, **k: sent.append((a, k)) or {})
    AethisClient.set_ruleset_visibility(object.__new__(AethisClient), "a:1", "public")
    assert sent == [(("PATCH", "/api/v1/public/rulesets/a:1/visibility"), {"json": {"visibility": "public"}})]


def _flat(output):
    return " ".join(output.split())


def test_confirmation_says_what_becomes_public(client):
    out = _flat(_invoke(client, ["a:1", "public"], input="n\n").output)
    assert "read its rules and evaluate it without an API key" in out
    assert "listed in the public catalogue" in out
    assert "when it is promoted" in out


def test_public_says_it_needs_to_be_live(client):
    out = _flat(_invoke(client, ["a:1", "public", "--yes"]).output)
    assert "once the ruleset is live" in out


def test_warns_when_description_was_cleared(client):
    client.set_ruleset_visibility.return_value = {"previous_visibility": "private", "description_sanitized": True}
    out = _flat(_invoke(client, ["a:1", "public", "--yes"]).output)
    assert "description was cleared" in out


@pytest.mark.parametrize("name", ["CI", "AETHIS_NONINTERACTIVE"])
def test_noninteractive_env_skips_the_prompt(client, monkeypatch, name):
    monkeypatch.setenv(name, "1")
    result = _invoke(client, ["a:1", "public"])
    assert result.exit_code == 0, result.output
    client.set_ruleset_visibility.assert_called_once_with("a:1", "public")


def test_api_error_exits_without_success(client):
    client.set_ruleset_visibility.side_effect = AethisAPIError(422, "refused")
    result = _invoke(client, ["a:1", "public", "--yes"])
    assert result.exit_code == 1
    assert "is now public" not in result.output
