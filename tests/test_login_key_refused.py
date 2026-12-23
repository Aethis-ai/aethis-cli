"""A refused key creation shows the server's own explanation."""

from __future__ import annotations

import re

import httpx
import pytest
from typer.testing import CliRunner

from aethis_cli import config
from aethis_cli.main import app


def _login(monkeypatch, tmp_path, response: httpx.Response) -> str:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    config.set_profile("default", base_url="https://test.invalid")
    monkeypatch.setattr("aethis_cli.auth.authenticate_with_clerk", lambda *_a: "token")
    monkeypatch.setattr("httpx.post", lambda *_a, **_k: response)
    result = CliRunner().invoke(app, ["login"], env={"AETHIS_BASE_URL": "https://test.invalid"}, input="")
    assert result.exit_code != 0
    return re.sub(r"\s+", " ", re.sub(r"\x1b\[[0-9;]*m", "", result.output))


@pytest.mark.parametrize(
    "body",
    [
        {"detail": "This account cannot create keys [code 7]."},
        {"detail": {"message": "This account cannot create keys [code 7]."}},
        {"error": "This account cannot create keys [code 7]."},
    ],
    ids=["text", "envelope", "error"],
)
def test_the_server_message_is_shown(monkeypatch, tmp_path, body):
    out = _login(monkeypatch, tmp_path, httpx.Response(403, json=body))
    assert "Key creation failed (HTTP 403): This account cannot create keys [code 7]." in out
    assert "aethis.legal" not in out


def test_control_characters_in_the_message_do_not_reach_the_terminal(monkeypatch, tmp_path):
    out = _login(monkeypatch, tmp_path, httpx.Response(403, json={"detail": "no\x1b]0;title\x07"}))
    assert "\x1b" not in out and "\x07" not in out


def test_an_html_error_page_is_not_dumped(monkeypatch, tmp_path):
    out = _login(monkeypatch, tmp_path, httpx.Response(502, text="<html><body>Bad gateway</body></html>"))
    assert "Key creation failed (HTTP 502)" in out
    assert "<html>" not in out
