"""Offline recorded-response fixtures, all synthetic. No external calls."""
import json
from time import monotonic
from unittest.mock import Mock
from uuid import uuid4

import pytest

from contracts.schemas import NanoExtractionResult, SuperVLTableRow, UltraSynthesisSection
from nemotron_router import Router, RouterError
from nemotron_router.capabilities import Capability, RateRefused


@pytest.fixture
def recorded():
    transport = Mock()
    transport.catalog.return_value = {"fixture": Capability(2000, frozenset({"text"}))}
    transport.complete.return_value = {
        "model": "fixture",
        "usage": {"prompt_tokens": 100, "completion_tokens": 7},
        "choices": [{"message": {"content": json.dumps({
            "doc_id": "paper", "title": "Recorded fixture", "url": "https://example.org",
            "relevance_score": 1, "raw_snippets": []})}}]}
    sink = Mock()
    router = Router(dict.fromkeys(("nano", "super_vl", "ultra"), "fixture"),
                    transport, sink, lambda payload: 100, deadline=monotonic() + 10)
    return router, transport, sink


def invoke(router, role="nano", schema=NanoExtractionResult):
    return router.invoke(role, [{"role": "user", "content": "synthetic-test-secret"}],
                         schema, run_id=uuid4(), operation_id="op")


@pytest.mark.parametrize("cache", [None, 40])
def test_recorded_usage(recorded, cache):
    router, transport, sink = recorded
    if cache is not None:
        transport.complete.return_value["usage"]["prompt_tokens_details"] = {"cached_tokens": cache}
    assert isinstance(invoke(router), NanoExtractionResult)
    sink.assert_called_once()
    operation, event = sink.call_args.args
    assert (operation, event["model_id"], event["input_tokens"], event["cached_tokens"]) == (
        "op", "fixture", 100, cache)


@pytest.mark.parametrize("issue", ["unknown", "vision", "context", "deadline"])
def test_before_dispatch(recorded, issue):
    router, transport, _ = recorded
    if issue == "unknown":
        router.models["nano"] = "missing"
    if issue == "context":
        router.max_tokens = 1901
    if issue == "deadline":
        router.deadline = monotonic()
    with pytest.raises(RouterError):
        if issue == "vision":
            invoke(router, "super_vl", SuperVLTableRow)
        else:
            invoke(router)
    transport.complete.assert_not_called()


def test_invalid_object_and_secret(recorded, caplog):
    router, transport, sink = recorded
    transport.complete.return_value["choices"][0]["message"]["content"] = '{"secret":"synthetic-test-secret"}'
    with pytest.raises(RouterError) as error:
        invoke(router)
    sink.assert_called_once()
    assert "synthetic-test-secret" not in str(error.value) + caplog.text + str(sink.call_args)


@pytest.mark.parametrize("success", [True, False])
def test_rate_refusal(recorded, success):
    router, transport, sink = recorded
    transport.complete.side_effect = [RateRefused(), transport.complete.return_value if success else RateRefused()]
    if success:
        invoke(router)
        sink.assert_called_once()
    else:
        with pytest.raises(RouterError):
            invoke(router)
        sink.assert_not_called()
    assert transport.complete.call_count == 2


def test_timeout(recorded):
    router, transport, sink = recorded
    transport.complete.side_effect = TimeoutError("synthetic-test-secret")
    with pytest.raises(RouterError, match="unknown"):
        invoke(router)
    transport.complete.assert_called_once()
    sink.assert_called_once_with("op", None)


@pytest.mark.parametrize("role,schema,value", [
    ("super_vl", SuperVLTableRow, dict(anchor="[paper:crop]", figure_id="fig", page_num=1,
     bbox=[0, 0, 1, 1], metric_name="time", value="0.05", unit="s", conditions="fixture", legible=True)),
    ("ultra", UltraSynthesisSection, dict(status="INSUFFICIENT_EVIDENCE", verified_evidence=[],
     analytical_synthesis=[], missing=["Comparable conditions"]))])
def test_other_recorded_roles(recorded, role, schema, value):
    router, transport, _ = recorded
    transport.catalog.return_value["fixture"] = Capability(2000, frozenset({"text", "image"}))
    transport.complete.return_value["choices"][0]["message"]["content"] = json.dumps(value)
    content = [{"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}}] if role == "super_vl" else "Summarize"
    result = router.invoke(role, [{"role": "user", "content": content}], schema,
                           run_id=uuid4(), operation_id="fixture-op")
    assert isinstance(result, schema)


def test_live_adapter_with_recorded_http(monkeypatch):
    from nemotron_router import capabilities

    connection = Mock()
    monkeypatch.setattr(capabilities, "HTTPSConnection", connection)
    http = connection.return_value
    response = http.getresponse.return_value
    response.status = 200
    response.read.return_value = b'{"data":[{"id":"fixture"}]}'
    cap = Capability(2000, frozenset({"text"}))
    adapter = capabilities.NebiusTransport("synthetic-test-secret", {"fixture": cap, "absent": cap})
    assert adapter.catalog(2) == {"fixture": cap}
    args, kwargs = http.request.call_args
    assert args == ("GET", "/v1/models")
    assert kwargs["headers"]["Authorization"] == "Bearer synthetic-test-secret"
    connection.assert_called_once_with("api.tokenfactory.nebius.com", timeout=2)
    response.status = 429
    with pytest.raises(RateRefused):
        adapter.complete({"model": "fixture"}, 1)
    assert http.request.call_args.args == ("POST", "/v1/chat/completions")
    assert http.close.call_count == 2
