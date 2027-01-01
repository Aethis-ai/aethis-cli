"""`aethis rulesets set-visibility` makes a published ruleset public or private.

Publishing into a rulebook leaves the ruleset private, so anonymous `decide`
does not work until its visibility is changed (#77).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from aethis_cli.client import AethisClient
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
