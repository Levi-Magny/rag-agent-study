"""Focused tests for Bedrock pricing and per-query usage isolation."""

import io
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from my_agent import api, my_rag
from my_agent.embeddings import LoggedBedrockEmbeddings
from my_agent.pricing import MODELS, TITAN_MODEL, UsageTracker, current_tracker, track_query

HAIKU = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
SONNET = "us.anthropic.claude-sonnet-4-5-20250929-v1:0"
SONNET_46 = "us.anthropic.claude-sonnet-4-6"
USAGE = {
    "input_tokens": 100,
    "output_tokens": 20,
    "cache_read_input_tokens": 30,
    "cache_creation_input_tokens": 10,
    "cache_creation": {
        "ephemeral_5m_input_tokens": 7,
        "ephemeral_1h_input_tokens": 3,
    },
}


@pytest.mark.parametrize(
    ("model", "rates"),
    [
        (HAIKU, ("1.10", "5.50", ".11", "1.375", "2.20")),
        (SONNET, ("3.30", "16.50", ".33", "4.125", "6.60")),
        (SONNET_46, ("3.30", "16.50", ".33", "4.125", "6.60")),
    ],
)
def test_price_calculation_including_cache_and_embedding(model, rates):
    tracker = UsageTracker(model, "us-east-1")
    tracker.claude(model, "query_rewrite", USAGE)
    tracker.claude(model, "generation", USAGE)
    tracker.embedding(TITAN_MODEL, 1000)
    result = tracker.report()
    input_rate, output_rate, read_rate, five_rate, hour_rate = map(
        Decimal, rates
    )
    expected = (
        2 * (Decimal("100") * input_rate + Decimal("20") * output_rate
             + Decimal("30") * read_rate + Decimal("7") * five_rate
             + Decimal("3") * hour_rate)
        + Decimal("1000") * Decimal(".02")
    ) / Decimal(1_000_000)
    assert result["complete"] is True
    assert Decimal(result["estimated_cost_usd"]) == expected


@pytest.mark.parametrize(
    ("model", "region", "usage", "embedding_model", "embedding_tokens", "reason"),
    [
        (HAIKU, "eu-west-1", USAGE, TITAN_MODEL, 10, "unpriced_region"),
        ("other", "us-east-1", USAGE, TITAN_MODEL, 10, "unpriced_claude_model"),
        (HAIKU, "us-east-1", USAGE, "other", 10, "unpriced_embedding_model"),
        (HAIKU, "us-east-1", USAGE, TITAN_MODEL, None, "embedding_tokens_unavailable"),
        (HAIKU, "us-east-1", {"input_tokens": 2, "output_tokens": 3},
         TITAN_MODEL, 10, "cache_read_input_tokens_unavailable"),
        (HAIKU, "us-east-1", {**USAGE, "cache_creation": None},
         TITAN_MODEL, 10, "cache_write_ttl_unavailable"),
    ],
)
def test_missing_data_never_becomes_zero(model, region, usage, embedding_model,
                                         embedding_tokens, reason):
    tracker = UsageTracker(model, region)
    tracker.claude(model, "generation", usage)
    tracker.embedding(embedding_model, embedding_tokens)
    report = tracker.report()
    assert not report["complete"]
    assert report["estimated_cost_usd"] is None
    assert reason in report["incomplete_reasons"]


@pytest.mark.parametrize("model", [HAIKU, SONNET, SONNET_46])
def test_real_query_without_cache_usage_fields_is_priced_for_supported_models(model):
    class NoCacheFieldsBedrock:
        def __init__(self):
            self.requests = []

        def invoke_model(self, **kwargs):
            if kwargs["modelId"] == TITAN_MODEL:
                payload = {"embedding": [0.1, 0.2], "inputTextTokenCount": 13}
            else:
                self.requests.append(json.loads(kwargs["body"]))
                payload = {
                    "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "answer"}],
                    "usage": {"input_tokens": 11, "output_tokens": 5},
                }
            return {"body": io.BytesIO(json.dumps(payload).encode())}

    bedrock = NoCacheFieldsBedrock()
    embeddings = LoggedBedrockEmbeddings(model_id=TITAN_MODEL, client=bedrock)
    db = MagicMock()
    db.similarity_search.side_effect = lambda *a, **k: (
        embeddings.embed_query("query"), []
    )[1]

    with track_query(model, "us-east-1") as tracker:
        answer, _ = my_rag.answer_question_with_sources("question", db, bedrock)

    report = tracker.report()
    claude_call = next(call for call in report["calls"] if call["kind"] == "claude")
    expected = (
        Decimal(11) * Decimal(MODELS[model]["input"])
        + Decimal(5) * Decimal(MODELS[model]["output"])
        + Decimal(13) * Decimal("0.02")
    ) / Decimal(1_000_000)
    assert answer == "answer"
    assert len(bedrock.requests) == 1
    assert "cache_control" not in json.dumps(bedrock.requests[0])
    assert claude_call["cache_read_input_tokens"] == 0
    assert claude_call["cache_creation_input_tokens"] == 0
    assert report["complete"]
    assert Decimal(report["estimated_cost_usd"]) == expected


@pytest.mark.parametrize("model", [HAIKU, SONNET, SONNET_46])
def test_missing_cache_usage_stays_incomplete_when_request_enables_caching(model):
    tracker = UsageTracker(model, "us-east-1")
    tracker.claude(
        model,
        "generation",
        {"input_tokens": 11, "output_tokens": 5},
        request={
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "text",
                            "text": "cached prompt",
                            "cache_control": {"type": "ephemeral"},
                        }
                    ],
                }
            ]
        },
    )
    tracker.embedding(TITAN_MODEL, 13)

    call = tracker.report()["calls"][0]
    report = tracker.report()
    assert call["cache_read_input_tokens"] is None
    assert call["cache_creation_input_tokens"] is None
    assert not report["complete"]
    assert report["estimated_cost_usd"] is None
    assert "cache_read_input_tokens_unavailable" in report["incomplete_reasons"]
    assert "cache_creation_input_tokens_unavailable" in report["incomplete_reasons"]


def test_unknown_model_without_cache_usage_is_not_assumed_uncached():
    tracker = UsageTracker("unknown-model", "us-east-1")
    tracker.claude(
        "unknown-model",
        "generation",
        {"input_tokens": 11, "output_tokens": 5},
        request={"messages": []},
    )
    tracker.embedding(TITAN_MODEL, 13)

    report = tracker.report()
    claude_call = report["calls"][0]
    assert claude_call["cache_read_input_tokens"] is None
    assert claude_call["cache_creation_input_tokens"] is None
    assert not report["complete"]
    assert report["estimated_cost_usd"] is None
    assert "unpriced_claude_model" in report["incomplete_reasons"]


class Bedrock:
    """Simulate model calls and include provider-reported token counts."""

    def __init__(self):
        self.claude_ids = []
        self.turn = 0

    def invoke_model(self, **kwargs):
        model = kwargs["modelId"]
        if model == TITAN_MODEL:
            payload = {"embedding": [0.1, 0.2], "inputTextTokenCount": 13}
        else:
            self.claude_ids.append(model)
            self.turn += 1
            contents = [
                {"type": "text", "text": "query"},
                {"type": "tool_use", "id": "tool-1", "name": "search_by_sections",
                 "input": {"sections": ["Intro"]}},
                {"type": "text", "text": "answer"},
            ]
            payload = {
                "stop_reason": "tool_use" if self.turn == 2 else "end_turn",
                "content": [contents[self.turn - 1]],
                "usage": {**USAGE, "cache_creation_input_tokens": 0},
            }
        return {"body": io.BytesIO(json.dumps(payload).encode())}


@pytest.mark.parametrize("model", [SONNET, SONNET_46])
def test_whole_query_tracks_rewrite_tool_and_extra_embedding(model):
    bedrock = Bedrock()
    embeddings = LoggedBedrockEmbeddings(model_id=TITAN_MODEL, client=bedrock)
    db = MagicMock()
    db.get_user_instruction.return_value = None
    db.similarity_search.side_effect = lambda *a, **k: (embeddings.embed_query("a"), [])[1]
    db.get_chunks_by_sections.side_effect = lambda *a: (embeddings.embed_query("b"), [])[1]
    history = [{"role": "user", "content": "first"},
               {"role": "assistant", "content": "reply"}]
    with track_query(model, "us-east-1") as tracker:
        answer, _ = my_rag.answer_question_with_sources("question", db, bedrock, history=history)
    report = tracker.report()
    assert answer == "answer"
    assert bedrock.claude_ids == [model] * 3
    assert [call["kind"] for call in report["calls"]] == [
        "claude", "embedding", "claude", "embedding", "claude",
    ]
    assert report["calls"][0]["operation"] == "query_rewrite"
    assert report["complete"]


def test_concurrent_queries_have_isolated_models_and_usage():
    barrier = Barrier(2)

    def work(model, count):
        with track_query(model, "us-east-1") as tracker:
            barrier.wait(timeout=10)
            tracker.claude(model, "generation", {**USAGE, "input_tokens": count})
            tracker.embedding(TITAN_MODEL, count)
            barrier.wait(timeout=10)
            return tracker.report()

    with ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(work, HAIKU, 11)
        two = pool.submit(work, SONNET, 22)
        results = [one.result(), two.result()]
    for report, model, count in zip(results, (HAIKU, SONNET), (11, 22)):
        assert report["model_id"] == model
        assert len(report["calls"]) == 2
        assert all(call["input_tokens"] == count for call in report["calls"])


@pytest.mark.parametrize("model", [HAIKU, SONNET, SONNET_46])
def test_api_model_selection_catalog_and_unknown_rejection(model):
    bedrock = Bedrock()
    bedrock.turn = 2
    embeddings = LoggedBedrockEmbeddings(model_id=TITAN_MODEL, client=bedrock)
    db = MagicMock()
    db.get_user_instruction.return_value = None
    db.similarity_search.side_effect = lambda *a, **k: (embeddings.embed_query("a"), [])[1]
    api.app.dependency_overrides[api.get_runtime] = lambda: api.ApiRuntime(db, bedrock)
    api.app.dependency_overrides[api.get_current_user] = lambda: "test-user"
    try:
        with TestClient(api.app) as client:
            models = client.get("/api/v1/models").json()["models"]
            assert {item["id"] for item in models} == {HAIKU, SONNET, SONNET_46}
            new_model = next(item for item in models if item["id"] == SONNET_46)
            assert new_model["checked_at"] == "2026-11-28"
            response = client.post("/api/v1/query", json={"question": "q", "model_id": model})
            assert response.status_code == 200
            assert response.json()["cost"]["complete"]
            assert bedrock.claude_ids == [model]
            assert client.post("/api/v1/query", json={"question": "q", "model_id": "bad"}).status_code == 422
    finally:
        api.app.dependency_overrides.pop(api.get_runtime, None)
        api.app.dependency_overrides.pop(api.get_current_user, None)


def test_cli_catalog_does_not_initialize_runtime(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["my-agent", "--list-models"])
    monkeypatch.setattr(my_rag, "build_bedrock_runtime_client", lambda: pytest.fail("unexpected"))
    my_rag.main()
    models = json.loads(capsys.readouterr().out)["models"]
    assert {item["id"] for item in models} == {HAIKU, SONNET, SONNET_46}


@pytest.mark.parametrize("model", [HAIKU, SONNET, SONNET_46])
def test_cli_query_uses_selected_model_and_prints_cost(monkeypatch, capsys, model):
    bedrock = Bedrock()
    bedrock.turn = 2
    embeddings = LoggedBedrockEmbeddings(model_id=TITAN_MODEL, client=bedrock)
    db = MagicMock()
    db.similarity_search.side_effect = lambda *a, **k: (embeddings.embed_query("a"), [])[1]
    monkeypatch.setattr(sys, "argv", ["my-agent", "--question", "q", "--model-id", model])
    monkeypatch.setattr(my_rag, "build_bedrock_runtime_client", lambda: bedrock)
    monkeypatch.setattr(my_rag, "EmbeddingDBControl", lambda **kwargs: db)
    my_rag.main()
    output = capsys.readouterr().out.splitlines()
    assert output[0] == "answer"
    assert json.loads(output[1].removeprefix("Custo estimado: "))["complete"]
    assert bedrock.claude_ids == [model]


def test_embedding_failure_inside_tool_marks_cost_incomplete():
    class FailingEmbeddingBedrock(Bedrock):
        def invoke_model(self, **kwargs):
            if kwargs["modelId"] == TITAN_MODEL and self.turn == 2:
                raise RuntimeError("unavailable")
            return super().invoke_model(**kwargs)

    bedrock = FailingEmbeddingBedrock()
    embeddings = LoggedBedrockEmbeddings(model_id=TITAN_MODEL, client=bedrock)
    db = MagicMock()
    db.similarity_search.side_effect = lambda *a, **k: (embeddings.embed_query("a"), [])[1]
    db.get_chunks_by_sections.side_effect = lambda *a: (embeddings.embed_query("b"), [])[1]
    history = [{"role": "user", "content": "first"},
               {"role": "assistant", "content": "reply"}]
    with track_query(HAIKU, "us-east-1") as tracker:
        my_rag.answer_question_with_sources("q", db, bedrock, history=history)
    report = tracker.report()
    assert report["estimated_cost_usd"] is None
    assert "embedding_tokens_unavailable" in report["incomplete_reasons"]
    assert current_tracker() is None


def test_configured_model_remains_default(monkeypatch):
    custom_model = "existing-profile"
    bedrock = Bedrock()
    bedrock.turn = 2
    monkeypatch.setattr(
        my_rag, "settings",
        my_rag.settings.model_copy(update={"bedrock_model_id": custom_model}),
    )
    my_rag.invoke_claude({"messages": []}, bedrock)
    assert bedrock.claude_ids == [custom_model]
