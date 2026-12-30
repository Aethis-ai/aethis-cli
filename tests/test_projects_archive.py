"""`aethis projects archive` says that rulesets are left in place."""

from unittest.mock import MagicMock

from typer.testing import CliRunner

from aethis_cli.commands import projects_cmd
from aethis_cli.main import app


def test_archive_says_rulesets_are_not_archived(monkeypatch):
    client = MagicMock()
    client.archive_project.return_value = {"previous_status": "ready"}
    monkeypatch.setattr(projects_cmd, "load_client_or_fallback", lambda: (MagicMock(), client))

    result = CliRunner().invoke(app, ["projects", "archive", "proj_1", "--yes"])

    assert result.exit_code == 0, result.output
    output = " ".join(result.output.split())
    assert "Its rulesets were not archived" in output
    assert "aethis rulesets list -p proj_1" in output
    assert "may include other projects' rulesets" in output
    assert "aethis rulesets archive <ruleset_id>" in output
    client.archive_ruleset.assert_not_called()
