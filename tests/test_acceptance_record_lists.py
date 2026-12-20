"""Test-contract ``record_lists``: list declarations used only while testing.

The engine digests the rows verbatim, so the CLI sends them unchanged and
only to an engine that advertises them; it never drops them silently.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
import respx
import typer

from aethis_cli.client import AethisClient
from aethis_cli.commands import generate_cmd
from tests.test_acceptance_contract import BASE, _assert_only_capability_probe, _openapi, _wire_run, _write_contract

RECORD_LISTS_CONTRACT = Path(__file__).parent / "fixtures" / "acceptance_contract_v1_record_lists.json"
# Computed by the engine's own request projection and contract hash on this
# fixture, once with and once without its record_lists member.
ENGINE_DIGEST_WITH_RECORD_LISTS = "sha256:dea45dc27df0e00e01543dde240f88494db04ff949ee3af65c1c41bbbdbb84fd"
ENGINE_DIGEST_WITHOUT_RECORD_LISTS = "sha256:a844dc2afe1d7799b03d824eb35f86103b4772f101995a6adbae66804da4e150"


def _pairs(value: Any) -> Any:
    """A JSON value with every object as an ordered list of pairs, so order is compared."""
    if isinstance(value, dict):
        return [(key, _pairs(item)) for key, item in value.items()]
    if isinstance(value, list):
        return [_pairs(item) for item in value]
    return value


def _fixture_contract(*, with_record_lists: bool) -> dict:
    raw = json.loads(RECORD_LISTS_CONTRACT.read_text(encoding="utf-8"))
    if not with_record_lists:
        raw.pop("record_lists")
    return raw


def _record_lists_openapi(*, advertised: bool) -> dict:
    spec = _openapi(contract=True)
    if advertised:
        spec["components"]["schemas"]["AddTestCaseRequest"]["properties"]["record_lists"] = {}
    return spec


def _upload_against_engine(
    respx_mock,
    tmp_path,
    contract: dict,
    *,
    readback: dict | None = None,
    post_response: dict | None = None,
    uploads: int = 1,
) -> httpx.Request:
    path = _write_contract(tmp_path, contract)
    posted: list[httpx.Request] = []
    respx_mock.get("/openapi.json").mock(return_value=httpx.Response(200, json=_record_lists_openapi(advertised=True)))

    def post(request: httpx.Request) -> httpx.Response:
        posted.append(request)
        return httpx.Response(201, json=post_response or {"added": 1, "replaced": len(posted) - 1})

    respx_mock.post("/api/v1/public/projects/proj/tests").mock(side_effect=post)
    expected_digest = (
        ENGINE_DIGEST_WITH_RECORD_LISTS if "record_lists" in contract else ENGINE_DIGEST_WITHOUT_RECORD_LISTS
    )
    body = {
        "authoring_acceptance_contract_version": 1,
        "expected_review_bindings": None,
        "record_lists": contract.get("record_lists"),
        "authoring_acceptance_contract_digest": expected_digest,
    }
    body.update(readback or {})
    respx_mock.get("/api/v1/public/projects/proj").mock(return_value=httpx.Response(200, json=body))
    for _ in range(uploads):
        with AethisClient("key", BASE) as client:
            generate_cmd._upload_test_cases(client, "proj", tmp_path, acceptance_contract_path=path)
    assert len(posted) == uploads
    return posted[-1]


@pytest.mark.parametrize(
    ("with_record_lists", "engine_digest"),
    [(True, ENGINE_DIGEST_WITH_RECORD_LISTS), (False, ENGINE_DIGEST_WITHOUT_RECORD_LISTS)],
    ids=["with", "without"],
)
def test_local_contract_digest_equals_the_engines(with_record_lists, engine_digest, tmp_path):
    path = _write_contract(tmp_path, _fixture_contract(with_record_lists=with_record_lists))
    loaded = generate_cmd._load_acceptance_contract(path)
    assert generate_cmd._acceptance_contract_digest(loaded) == engine_digest


@respx.mock(base_url=BASE)
def test_record_lists_are_sent_unchanged_in_bytes_and_order(respx_mock, tmp_path):
    contract = _fixture_contract(with_record_lists=True)
    request = _upload_against_engine(respx_mock, tmp_path, contract)

    sent = dict(json.loads(request.content, object_pairs_hook=list))
    assert sent["record_lists"] == _pairs(contract["record_lists"])
    exact = json.dumps(contract["record_lists"], ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    assert exact.encode("utf-8") in request.content


@respx.mock(base_url=BASE)
def test_every_replacement_resends_record_lists(respx_mock, tmp_path):
    # A replacement without the rows clears them on the engine, so a repeat
    # upload of the same contract must carry them again, not only the first.
    contract = _fixture_contract(with_record_lists=True)
    request = _upload_against_engine(respx_mock, tmp_path, contract, uploads=2)
    assert json.loads(request.content)["record_lists"] == contract["record_lists"]


@respx.mock(base_url=BASE, assert_all_called=False)
def test_engine_reporting_cleared_record_lists_is_an_error(respx_mock, tmp_path):
    with pytest.raises(generate_cmd.AcceptanceContractError, match="cleared record_lists"):
        _upload_against_engine(
            respx_mock,
            tmp_path,
            _fixture_contract(with_record_lists=True),
            post_response={"added": 1, "replaced": 1, "record_lists_cleared": True},
        )


@respx.mock(base_url=BASE)
def test_cleared_flag_is_expected_for_a_contract_without_record_lists(respx_mock, tmp_path):
    request = _upload_against_engine(
        respx_mock,
        tmp_path,
        _fixture_contract(with_record_lists=False),
        post_response={"added": 1, "replaced": 1, "record_lists_cleared": True},
    )
    assert "record_lists" not in json.loads(request.content)


@pytest.mark.parametrize("probe", [None, False], ids=["unreadable", "not-advertised"])
def test_record_lists_probe_must_answer_yes_once_the_contract_is_supported(tmp_path, probe):
    client = MagicMock()
    client.supports_test_acceptance_contract.return_value = True
    client.supports_test_record_lists.return_value = probe
    path = _write_contract(tmp_path, _fixture_contract(with_record_lists=True))
    with pytest.raises(generate_cmd.AcceptanceContractError, match="does not support record_lists"):
        generate_cmd._prepare_test_upload(client, tmp_path, acceptance_contract_path=path)
    _assert_only_capability_probe(client)


@pytest.mark.parametrize(("cleared", "shown"), [(True, True), (False, False), (None, False)])
@respx.mock(base_url=BASE)
def test_replacement_without_rows_says_when_it_cleared_stored_rows(respx_mock, tmp_path, monkeypatch, cleared, shown):
    messages: list[str] = []
    monkeypatch.setattr(generate_cmd, "info", messages.append)
    response: dict = {"added": 1, "replaced": 1}
    if cleared is not None:
        response["record_lists_cleared"] = cleared
    _upload_against_engine(respx_mock, tmp_path, _fixture_contract(with_record_lists=False), post_response=response)
    notes = [m for m in messages if "record_lists" in m]
    assert bool(notes) is shown
    if shown:
        assert "cleared" in notes[0]


@respx.mock(base_url=BASE)
def test_contract_without_record_lists_sends_no_key(respx_mock, tmp_path):
    request = _upload_against_engine(respx_mock, tmp_path, _fixture_contract(with_record_lists=False))
    assert "record_lists" not in json.loads(request.content)


@pytest.mark.parametrize(
    ("schema", "message"),
    [
        (
            httpx.Response(200, json=_record_lists_openapi(advertised=False)),
            "this engine does not support record_lists in test contracts; upgrade the engine",
        ),
        (httpx.Response(500), "before replacing tests"),
    ],
    ids=["not-advertised", "unreadable"],
)
@respx.mock(base_url=BASE, assert_all_called=False)
def test_engine_without_record_lists_is_refused_before_any_write(respx_mock, tmp_path, schema, message):
    path = _write_contract(tmp_path, _fixture_contract(with_record_lists=True))
    respx_mock.get("/openapi.json").mock(return_value=schema)
    post = respx_mock.post("/api/v1/public/projects/proj/tests").mock(return_value=httpx.Response(201, json={}))
    with AethisClient("key", BASE) as client:
        with pytest.raises(generate_cmd.AcceptanceContractError, match=message):
            generate_cmd._upload_test_cases(client, "proj", tmp_path, acceptance_contract_path=path)
    assert not post.called


def test_run_with_unsupported_record_lists_stops_before_any_mutation(tmp_path, monkeypatch):
    client = MagicMock()
    client.supports_test_acceptance_contract.return_value = True
    client.supports_test_record_lists.return_value = False
    _wire_run(monkeypatch, tmp_path, client)
    path = _write_contract(tmp_path, _fixture_contract(with_record_lists=True))

    with pytest.raises(typer.Exit) as raised:
        generate_cmd._run_generate(
            project_id=None,
            poll=False,
            timeout=1,
            mode="refine",
            extra_hint="must never be appended",
            acceptance_contract=path,
        )

    assert raised.value.exit_code == 1
    _assert_only_capability_probe(client)
    client.supports_test_record_lists.assert_called_once_with()


@respx.mock(base_url=BASE)
def test_readback_that_lost_record_lists_stops_before_generation(respx_mock, tmp_path):
    with pytest.raises(generate_cmd.AcceptanceContractError, match="exact acceptance-contract"):
        _upload_against_engine(
            respx_mock, tmp_path, _fixture_contract(with_record_lists=True), readback={"record_lists": None}
        )


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "null is not valid"),
        ({"key": "visit.list"}, "array of objects"),
        (["visit.list"], "array of objects"),
        ([{"key": f"list.{n}"} for n in range(51)], "at most 50"),
    ],
    ids=["null", "object", "non-object-row", "too-many"],
)
def test_malformed_record_lists_are_refused_locally(tmp_path, value, message):
    contract = _fixture_contract(with_record_lists=False)
    contract["record_lists"] = value
    with pytest.raises(generate_cmd.AcceptanceContractError, match=message):
        generate_cmd._load_acceptance_contract(_write_contract(tmp_path, contract))
