"""Tables never cut characters out of a slug or id: it is what the next command needs."""

from __future__ import annotations

import re

import pytest

from aethis_cli.commands import fields_cmd, projects_cmd, rulebooks_cmd, rulesets_cmd
from aethis_cli.output import console
from aethis_cli.render import RUNTIME, OutputFormat

SLUGS = [
    "aethis/concessionary-travel-pass",
    "aethis/construction-all-risks",
    "aethis/consumer-credit-prequalification",
    "aethis/spacecraft-crew-certification",
    "aethis/uk-fsm/universal-infant-entitlement",
]
UNNAMED_ID = "universal_infant_entitlement:20260412-0a1b2c3d"


@pytest.fixture
def terminal(monkeypatch, capsys):
    """Print a table at a given terminal width and return the plain text."""
    monkeypatch.setattr(RUNTIME, "output", OutputFormat.TABLE)

    def render(build, width: int) -> str:
        monkeypatch.setattr(console, "_width", width)
        console.print(build())
        return re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)

    return render


def _public_rulesets() -> list[dict]:
    rows = [
        {
            "slug": slug,
            "ruleset_id": f"{slug.rsplit('/', 1)[-1].replace('-', '_')}:20260412-{n}f3e2d1c",
            "name": "A display name of ordinary length",
            "description": "A sentence or two of description that is far too long to fit beside the other columns.",
            "field_count": 11,
            "rule_count": 9,
        }
        for n, slug in enumerate(SLUGS)
    ]
    return [*rows, {**rows[0], "slug": None, "ruleset_id": UNNAMED_ID}]


@pytest.mark.parametrize("width", [60, 80, 100, 120, 160, 240])
def test_public_list_shows_every_slug_whole(terminal, width):
    out = terminal(lambda: rulesets_cmd._build_public_table(_public_rulesets()), width)
    for name in [*SLUGS, UNNAMED_ID]:
        assert name in out, f"{name} is not whole at {width} columns:\n{out}"
    assert "…" not in out.split("Hidden to fit")[0]
    assert all(len(line) <= width for line in out.splitlines())


def test_narrow_list_names_the_columns_it_hid_and_wide_list_hides_none(terminal):
    narrow = terminal(lambda: rulesets_cmd._build_public_table(_public_rulesets()), 80)
    assert "Hidden to fit: Ruleset ID, Description" in narrow
    wide = terminal(lambda: rulesets_cmd._build_public_table(_public_rulesets()), 240)
    assert "Hidden to fit" not in wide
    assert "Description" in wide


def test_a_terminal_narrower_than_the_slug_loses_no_characters(terminal):
    out = terminal(lambda: rulesets_cmd._build_public_table(_public_rulesets()), 30)
    joined = re.sub(r"[^A-Za-z0-9/_:-]", "", out)
    for name in [*SLUGS, UNNAMED_ID]:
        assert name in joined


def _run_list(monkeypatch, module, function, client_method, payload, *args, **kwargs):
    from unittest.mock import MagicMock

    client = MagicMock()
    getattr(client, client_method).return_value = payload
    for loader in ("load_client_or_fallback", "load_client_or_anon"):
        if hasattr(module, loader):
            monkeypatch.setattr(module, loader, lambda: (None, client))
    function(*args, **kwargs)


def test_the_other_list_tables_keep_identifiers_whole(monkeypatch, capsys):
    monkeypatch.setattr(RUNTIME, "output", OutputFormat.TABLE)
    monkeypatch.setattr(console, "_width", 80)
    long_id = "consumer_credit_prequalification:20260412-0a1b2c3d"

    project = {"project_id": "proj_i1HyinBtFJniayUC", "name": "Consumer credit " * 3, "status": "active"}
    project |= {"latest_ruleset_id": long_id, "created_at": "2026-04-12T00:00:00Z"}
    _run_list(monkeypatch, projects_cmd, projects_cmd.list_projects, "list_projects", [project], include_archived=False)
    out = capsys.readouterr().out
    assert project["project_id"] in out and long_id in out

    ruleset = {"ruleset_id": long_id, "name": "Consumer credit " * 3, "status": "active", "version": "v1"}
    _run_list(
        monkeypatch,
        rulesets_cmd,
        rulesets_cmd.list_rulesets,
        "list_rulesets",
        [ruleset],
        rulebook=None,
        project_id="proj_1",
        status=None,
        public=False,
        limit=20,
        offset=0,
    )
    assert long_id in capsys.readouterr().out

    versions = {"versions": [{"bundle_id": long_id, "version": "v1", "state": "live", "created_at": "2026-04-12"}]}
    _run_list(monkeypatch, rulesets_cmd, rulesets_cmd.show_ruleset, "show_ruleset_in_rulebook", versions, "a/b", "name")
    assert long_id in capsys.readouterr().out

    rulebook = {"slug": SLUGS[-1], "rulebook_id": "rb_0123456789abcdef", "name": "A name " * 6, "domain": "d" * 20}
    console.print(rulebooks_cmd._build_rulebooks_table([rulebook]))
    assert SLUGS[-1] in capsys.readouterr().out

    field = {"field_id": "credit.applicant.existing_monthly_commitments", "field_type": "integer"}
    field["description"] = "What the applicant already pays each month. " * 3
    _run_list(monkeypatch, fields_cmd, fields_cmd._show_fields, "get_schema", {"fields": [field]}, SLUGS[2])
    assert field["field_id"] in capsys.readouterr().out
