"""Server-supplied text must not drive the terminal or forge output (#149).

Each case feeds one hostile string through a command on a forced-terminal
console and checks that nothing in it reaches the output as anything but
visible text.
"""

from __future__ import annotations

import re
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

from aethis_cli.errors import AethisAPIError
from aethis_cli.main import app
from aethis_cli.output import console, render_api_error

HOSTILE = (
    "A\x1b[2J"  # clear screen
    "\x1b]8;;https://evil.example\x07"  # OSC 8 hidden link
    "\x1b]0;title\x07"  # window title
    "\x9b31m"  # C1 CSI
    "\u202e"  # bidirectional override
    "[link=https://evil.example]x[/link][/nope]"  # Rich markup
    "\nFAKE-LINE"
)

_SGR = re.compile(r"\x1b\[[0-9;]*m")


@pytest.fixture(autouse=True)
def _terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    from rich.color import ColorSystem

    monkeypatch.setattr(console, "_force_terminal", True)
    monkeypatch.setattr(console, "_color_system", ColorSystem.STANDARD)
    monkeypatch.setattr(console, "_width", 100_000)


def _assert_safe(out: str) -> None:
    plain = _SGR.sub("", out)
    for raw in ("\x1b[2J", "\x1b]8;", "\x1b]0;", "\x07", "\x9b", "\u202e"):
        assert raw not in out, f"raw {raw!r} reached the terminal"
    # A line behind the "│" gutter is visibly quoted server prose, not CLI output.
    assert not re.search(r"^(?!\s*│ )\W*FAKE-LINE", plain, re.MULTILINE), "a value started its own line"
    # Positive control: the value was printed, and the markup stayed literal.
    assert "\\x1b" in plain
    assert "[link=https://evil.example]" in plain


def _invoke(args: list[str], **patches: object) -> str:
    """Run a command with ``module__name`` patches applied."""
    started = [patch(f"aethis_cli.commands.{k.replace('__', '.')}", v) for k, v in patches.items()]
    for p in started:
        p.start()
    try:
        result = CliRunner().invoke(app, args)
    finally:
        for p in reversed(started):
            p.stop()
    if result.exception and not isinstance(result.exception, SystemExit):
        raise result.exception
    return result.output


def _loader(client: MagicMock) -> MagicMock:
    return MagicMock(return_value=(MagicMock(), client))


def _capture(capsys: pytest.CaptureFixture[str], fn, *args, **kwargs) -> str:
    fn(*args, **kwargs)
    return capsys.readouterr().out


H = HOSTILE


def _error_envelope(capsys, tmp_path):
    detail = {
        "message": H,
        "hint": H,
        "failures": [{"source_id": H, "reason_code": H, "message": H}, H],
    }
    return _capture(capsys, render_api_error, 422, detail)


def _account(args: list[str], status: int, body: object) -> str:
    resp = MagicMock(status_code=status)
    resp.json.return_value = body
    with patch("httpx.get", return_value=resp), patch("httpx.post", return_value=resp):
        return _invoke(
            args,
            account_cmd___resolve_server=MagicMock(return_value=("https://x.example", "default")),
            account_cmd___announce_target=MagicMock(),
            account_cmd___clerk_auth=MagicMock(return_value="t"),
            account_cmd___fetch_permissions=MagicMock(return_value=(None, {"decide"})),
            account_cmd__save_api_key=MagicMock(),
        )


def _account_keys_error(capsys, tmp_path):
    return _account(["account", "keys"], 500, {"detail": H})


def _account_keys_table(capsys, tmp_path):
    return _account(["account", "keys"], 200, [{"key_id": H, "name": H, "scopes": [H], "rate_limit_tier": H}])


def _account_generate(capsys, tmp_path):
    body = {"full_key": "ak_test", "key_id": H, "name": H, "scopes": [H], "rate_limit_tier": H}
    return _account(["account", "generate", "--name", "n", "--scope", "decide"], 201, body)


def _decision_view(capsys, tmp_path):
    from aethis_cli import contract, decision_view

    reference = {
        k: H for k in ("title", "authority", "locator", "source_version", "licence", "verified_at", "content_digest")
    }
    cited = [contract.CitedCriterion(criterion_id=H, group=H, title=H, references=(reference,))]
    identity = {
        k: H
        for k in (
            "slug",
            "ruleset_id",
            "rulebook_id",
            "ruleset_version",
            "content_digest",
            "engine_version",
            "decision_id",
            "inputs_hash",
        )
    }
    with (
        patch.object(contract, "blocking_field_errors", return_value={H: H}),
        patch.object(contract, "contract_violations", return_value=[H]),
        patch.object(contract, "resolved_identity", return_value=MagicMock(**identity, unresolved=[H])),
        patch.object(contract, "quoted_text", return_value=H),
        patch.object(contract, "reference_link", return_value=H),
    ):
        decision_view.print_blocking_errors({})
        decision_view.print_identity({})
        decision_view.print_sources(cited)
    return capsys.readouterr().out


def _decide_trace(capsys, tmp_path):
    from aethis_cli.commands.decide_cmd import _print_explanation, _print_trace

    for requirements in ([{"title": H, "reason": H}], {H: {"reason": H}, "b": H}):
        _print_trace(
            {
                "path": H,
                "group_statuses": {H: H},
                "requirements": requirements,
                "satisfied_requirement": H,
                "failing_requirements": [{"title": H}, H],
            }
        )
    criterion = {"title": H, "criterion_id": H, "supporting_facts": [{"field": H, "value": H}]}
    _print_explanation(
        {
            "decision_path": H,
            "groups": [{"group": H, "status": H, "criteria": [criterion]}],
            "unused_facts": [H],
        }
    )
    return capsys.readouterr().out


def _status(capsys, tmp_path):
    from aethis_cli.commands import status_cmd

    client = MagicMock()
    client.get_status.return_value = {
        "project_status": H,
        "generation_contract_version": 1,
        "telemetry_availability": H,
        "worker_lifecycle": H,
        "retry_readiness": H,
        "job": {"status": H, "progress_percent": H, "error_message": H},
        "latest_ruleset_id": H,
    }
    target = status_cmd._Target("https://x.example", "default", None)
    with (
        patch.object(status_cmd, "resolve_cached_key", return_value="k"),
        patch.object(status_cmd, "AethisClient", return_value=client),
    ):
        return _capture(capsys, status_cmd._print_generation_section, "proj_1", target)


def _generate_failed_job(capsys, tmp_path):
    from aethis_cli.commands.generate_cmd import _poll_until_done

    client = MagicMock()
    client.get_status.return_value = {"job": {"status": "failed", "error_message": H}}
    return _capture(capsys, _poll_until_done, client, "proj_1", tmp_path, no_progress=True)


def _generate_value_space(capsys, tmp_path):
    import typer

    from aethis_cli.commands.generate_cmd import _sync_value_spaces

    client = MagicMock()
    client.get_value_space.side_effect = AethisAPIError(500, {"message": H})
    with pytest.raises(typer.Exit):
        _sync_value_spaces(client, tmp_path, {"space"})
    return capsys.readouterr().out


def _review(capsys, tmp_path):
    client = MagicMock()
    client.review.return_value = {
        "score": 1,
        "strengths": [H],
        "next_skill": {"message": H, "actionable_via": H, "docs_url": H},
        "coaching": H,
        "checks": [{"id": H, "status": H, "group": H, "evidence": H}],
    }
    return _invoke(
        ["review", "proj_1", "--verbose"],
        review_cmd__load_project_config=MagicMock(),
        review_cmd__resolve_api_key=MagicMock(return_value="k"),
        review_cmd__resolve_anthropic_key=MagicMock(return_value=None),
        review_cmd__make_authed_client=MagicMock(return_value=client),
    )


def _fields_discover(capsys, tmp_path):
    client = MagicMock()
    client.discover_fields.return_value = {"fields": [], "critical_gaps": [H], "recommendation": H}
    cfg = MagicMock(config_path=tmp_path)
    return _invoke(
        ["fields", "discover"],
        fields_cmd__load_project_config=MagicMock(return_value=cfg),
        fields_cmd__resolve_api_key=MagicMock(return_value="k"),
        fields_cmd__resolve_anthropic_key=MagicMock(return_value=None),
        fields_cmd__make_authed_client=MagicMock(return_value=client),
        fields_cmd___ensure_project_and_sources=MagicMock(return_value="proj_1"),
        fields_cmd___report_hidden_on_server=MagicMock(),
    )


def _project_show(capsys, tmp_path):
    client = MagicMock()
    client.get_project.return_value = {
        k: H for k in ("name", "project_id", "section_id", "status", "latest_ruleset_id")
    }
    return _invoke(["projects", "show", "proj_1"], projects_cmd__load_client_or_fallback=_loader(client))


def _ruleset_promote(capsys, tmp_path):
    client = MagicMock()
    client.promote_ruleset_to_live.return_value = {
        "new_rulebook_version": H,
        "prior_live_archived_id": H,
        "cut_reason": H,
    }
    return _invoke(
        ["rulesets", "promote-to-live", "rb_1", "name", "a:1"],
        rulesets_cmd__load_client_or_fallback=_loader(client),
    )


_NODES = [{"id": H, "type": H, "label": H}]


def _ruleset_graph(capsys, tmp_path):
    client = MagicMock()
    client.get_ruleset_graph.return_value = {"name": H, "slug": H, "graph": {"nodes": _NODES}}
    return _invoke(["rulesets", "graph", "a:20260101-abc1234"], rulesets_cmd__load_client_or_anon=_loader(client))


def _rulebook_test_add(capsys, tmp_path):
    cases = tmp_path / "cases.yaml"
    cases.write_text("- name: n\n  field_values: {}\n  expected_outcome: eligible\n")
    client = MagicMock()
    client.add_rulebook_test_case.return_value = {"tc_id": H, "name": H, "expected_outcome": H}
    return _invoke(
        ["rulebooks", "tests", "add", "rb_1", "-f", str(cases)],
        rulebooks_cmd__load_client_or_fallback=_loader(client),
    )


def _rulebook_tables(capsys, tmp_path):
    from aethis_cli.commands.rulebooks_cmd import _build_graph_nodes_table

    client = MagicMock()
    client.list_rulebook_test_cases.return_value = {"test_cases": [{"tc_id": H, "name": H, "expected_outcome": H}]}
    out = _invoke(["rulebooks", "tests", "list", "rb_1"], rulebooks_cmd__load_client_or_fallback=_loader(client))
    console.print(_build_graph_nodes_table(_NODES, "t"))
    return out + capsys.readouterr().out


def _explain(capsys, tmp_path):
    client = MagicMock(base_url="https://x.example")
    client.explain.return_value = {"criteria": [{"group": H, "title": H, "rule_text": H}]}
    client.get_ruleset_explanation.return_value = client.explain.return_value
    return _invoke(["explain", "-b", "a:20260101-abc1234"], explain_cmd__load_client_or_anon=_loader(client))


def _test_results(capsys, tmp_path):
    client = MagicMock()
    client.run_tests.return_value = {
        "total": 1,
        "passed": 0,
        "failed": 1,
        "results": [{"name": H, "expected": H, "actual": H, "passed": False}],
    }
    return _invoke(
        ["test"],
        test_cmd__load_project_config=MagicMock(),
        test_cmd__resolve_api_key=MagicMock(return_value="k"),
        test_cmd__make_authed_client=MagicMock(return_value=client),
        test_cmd__write_state=MagicMock(),
    )


def _usage(capsys, tmp_path):
    client = MagicMock()
    client.usage.return_value = {"tier": H, "classes": [{"class": H, "used": H, "limit": H}]}
    client.get_usage.return_value = client.usage.return_value
    return _invoke(
        ["usage"],
        usage_cmd__resolve_cached_key=MagicMock(return_value="k"),
        usage_cmd__AethisClient=MagicMock(return_value=client),
    )


def _listing(method: str, result: object, args: list[str], module: str, **patches: object) -> str:
    client = MagicMock()
    getattr(client, method).return_value = result
    patches[f"{module}__load_client_or_fallback"] = _loader(client)
    return _invoke(args, **patches)


def _projects_list(capsys, tmp_path):
    row = {"project_id": H, "name": H, "status": H, "latest_ruleset_id": H, "created_at": H}
    return _listing("list_projects", [row], ["projects", "list"], "projects_cmd")


def _rulesets_public(capsys, tmp_path):
    client = MagicMock()
    client.__enter__.return_value = client
    client.list_public_rulesets.return_value = [{"slug": H, "ruleset_id": H, "name": H, "description": H}]
    return _invoke(["rulesets", "list", "--public"], rulesets_cmd__make_anonymous_client=MagicMock(return_value=client))


def _rulesets_project(capsys, tmp_path):
    row = {"ruleset_id": H, "name": H, "status": H, "version": H, "created_at": H}
    return _listing("list_rulesets", [row], ["rulesets", "list", "-p", "proj_1"], "rulesets_cmd")


def _rulesets_in_rulebook(capsys, tmp_path):
    row = {"ruleset_name": H, "display_name": H, "live_version": H, "states": [H]}
    return _listing("list_rulesets_in_rulebook", {"rulesets": [row]}, ["rulesets", "list", "rb_1"], "rulesets_cmd")


def _ruleset_versions(capsys, tmp_path):
    result = {
        "display_name": H,
        "live_version": H,
        "versions": [{"bundle_id": H, "version": H, "state": H, "created_at": H}],
    }
    return _listing("show_ruleset_in_rulebook", result, ["rulesets", "show", "rb_1", "name"], "rulesets_cmd")


def _rulebooks_list(capsys, tmp_path):
    row = {"slug": H, "rulebook_id": H, "name": H, "domain": H, "status": H}
    return _listing(
        "list_rulebooks",
        [row],
        ["rulebooks", "list"],
        "rulebooks_cmd",
        rulebooks_cmd__resolve_cached_key=MagicMock(return_value="k"),
    )


def _fields_list(capsys, tmp_path):
    client = MagicMock()
    client.get_schema.return_value = {
        "fields": [{"field_id": H, "field_type": H, "description": H, "enum_values": [H]}]
    }
    return _invoke(["fields", "-b", "a:20260101-abc1234"], fields_cmd__load_client_or_anon=_loader(client))


def _rulesets_project_title(capsys, tmp_path):
    row = {"ruleset_id": H, "name": H}
    return _listing("list_rulesets", [row], ["rulesets", "list", "-p", H], "rulesets_cmd")


def _fields_title(capsys, tmp_path):
    client = MagicMock()
    client.get_schema.return_value = {"fields": [{"field_id": H, "field_type": H, "description": H}]}
    return _invoke(["fields", "-b", H], fields_cmd__load_client_or_anon=_loader(client))


def _explain_title(capsys, tmp_path):
    client = MagicMock(base_url="https://x.example")
    client.explain.return_value = {"criteria": [{"group": H, "title": H, "rule_text": H}]}
    return _invoke(["explain", "-b", H], explain_cmd__load_client_or_anon=_loader(client))


def _decide_result(capsys, tmp_path):
    client = MagicMock(base_url="https://x.example")
    client.decide.return_value = {
        "decision": H,
        "fields_provided": H,
        "fields_evaluated": H,
        "missing_fields": [H],
        "next_question": {"question": H, "field_id": H, "weight": H},
    }
    return _invoke(
        ["decide", "-b", "a:20260101-abc1234", "-i", "{}"],
        decide_cmd__load_client_or_anon=_loader(client),
    )


def test_two_values_cannot_combine_into_markup(capsys, tmp_path) -> None:
    """Each half is inert alone; side by side they spell a Rich tag."""
    from aethis_cli.commands.decide_cmd import _print_explanation, _print_trace

    criterion = {"title": "t", "supporting_facts": [{"field": "[/", "value": "x]"}]}
    _print_explanation({"groups": [{"group": "g", "criteria": [criterion]}]})
    _print_trace({"requirements": {"[/": "x]"}})
    out = _SGR.sub("", capsys.readouterr().out)
    assert "[/ = x]" in out
    assert "[/: x]" in out

    cases = tmp_path / "cases.yaml"
    cases.write_text("- name: n\n  field_values: {}\n  expected_outcome: eligible\n")
    client = MagicMock()
    client.add_rulebook_test_case.return_value = {
        "tc_id": "[link=http://evil.example",
        "name": "]click",
        "expected_outcome": "eligible",
    }
    out = _invoke(
        ["rulebooks", "tests", "add", "rb_1", "-f", str(cases)],
        rulebooks_cmd__load_client_or_fallback=_loader(client),
    )
    assert "\x1b]8;" not in out
    assert "[link=http://evil.example  ]click" in _SGR.sub("", out)


@pytest.mark.parametrize(
    "value",
    ["[", "[1]", "a[b]c", "[/x]", "\\[red]", "\\\\[/]", "[@click=x]", "plain"],
)
def test_markup_safe_renders_the_value_unchanged(value: str) -> None:
    from rich.text import Text

    from aethis_cli._terminal_safe import markup_safe

    assert Text.from_markup(f"{markup_safe(value)}|").plain == f"{value}|"


def test_list_tables_escape_control_characters(capsys) -> None:
    client = MagicMock()
    name = "A\x1b[2J\x9b31m\u202e"
    client.list_projects.return_value = [{"project_id": "proj_1", "name": name, "status": "ready"}]
    out = _invoke(["projects", "list"], projects_cmd__load_client_or_fallback=_loader(client))
    for raw in ("\x1b[2J", "\x9b", "\u202e"):
        assert raw not in out
    assert "\\x1b" in _SGR.sub("", out)


@pytest.mark.parametrize(
    "case",
    [
        _error_envelope,
        _account_keys_error,
        _account_keys_table,
        _account_generate,
        _decision_view,
        _decide_trace,
        _status,
        _generate_failed_job,
        _generate_value_space,
        _review,
        _fields_discover,
        _project_show,
        _ruleset_promote,
        _ruleset_graph,
        _rulebook_test_add,
        _rulebook_tables,
        _explain,
        _test_results,
        _usage,
        _projects_list,
        _rulesets_public,
        _rulesets_project,
        _rulesets_in_rulebook,
        _ruleset_versions,
        _rulebooks_list,
        _fields_list,
        _rulesets_project_title,
        _fields_title,
        _explain_title,
        _decide_result,
    ],
    ids=lambda f: f.__name__.lstrip("_"),
)
def test_server_text_cannot_drive_the_terminal(case, capsys, tmp_path) -> None:
    _assert_safe(case(capsys, tmp_path))


def test_list_table_placeholder_is_not_printed_as_markup(capsys) -> None:
    out = _listing(
        "list_rulebooks",
        [{"rulebook_id": "rb_1"}],
        ["rulebooks", "list"],
        "rulebooks_cmd",
        rulebooks_cmd__resolve_cached_key=MagicMock(return_value="k"),
    )
    assert "—" in out
    assert "[dim]" not in out
