"""Tests for authenticated SSE queries and Bedrock response streams."""

import asyncio
import io
import json

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from my_agent import api
from my_agent.pricing import current_tracker

SONNET_MODELS = [
    "us.anthropic.claude-sonnet-4-5-20250929-v1:0",
    "us.anthropic.claude-sonnet-4-6",
]


def _bedrock_chunk(event):
    return {"chunk": {"bytes": json.dumps(event).encode("utf-8")}}


class FakeBedrockStream:
    """Provide queued Anthropic events in a Bedrock response stream."""

    def __init__(self, streams):
        self.streams = iter(streams)
        self.requests = []
        self.model_ids = []

    def invoke_model_with_response_stream(self, **kwargs):
        self.requests.append(json.loads(kwargs["body"]))
        self.model_ids.append(kwargs["modelId"])
        events = (_bedrock_chunk(event) for event in next(self.streams))
        return {"body": iter(events)}


class FakeDB:
    def __init__(self, documents):
        self.documents = documents
        self.section_calls = []
        self.instruction = None

    def get_user_instruction(self, user_id):
        assert user_id == "test-user"
        return self.instruction

    def similarity_search(self, query, *, k, user_id):
        assert query == "What is in the documents?"
        assert k == 7
        assert user_id == "test-user"
        return self.documents

    def get_chunks_by_sections(self, sections, *, user_id):
        self.section_calls.append((sections, user_id))
        return []


@pytest.fixture
def streaming_client(monkeypatch):
    document = Document(
        page_content="supporting text",
        metadata={
            "_filename": "source.pdf",
            "_chunk_index": 3,
            "dl_meta": {
                "origin": {"filename": "source.pdf", "page_no": 8},
                "headings": ["Section 2"],
            },
        },
    )
    db = FakeDB([document])
    bedrock = FakeBedrockStream([])
    previous_overrides = api.app.dependency_overrides.copy()
    api.app.dependency_overrides.clear()
    api.app.dependency_overrides[api.get_runtime] = lambda: api.ApiRuntime(
        db_control=db, bedrock_client=bedrock
    )
    api.app.dependency_overrides[api.get_current_user] = lambda: "test-user"
    with TestClient(api.app) as client:
        yield client, db, bedrock
    api.app.dependency_overrides.clear()
    api.app.dependency_overrides.update(previous_overrides)


def _parse_sse(response):
    """Parse complete SSE frames without relying on timing."""
    parsed = []
    for frame in response.text.strip().split("\n\n"):
        fields = {}
        for line in frame.splitlines():
            if line.startswith("event:"):
                fields["event"] = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                fields.setdefault("data", []).append(
                    line.removeprefix("data:").strip()
                )
        if fields:
            parsed.append(
                (fields["event"], json.loads("\n".join(fields["data"])))
            )
    return parsed


def _tool_turn_events():
    return [
        {"type": "message_start", "message": {"usage": {"input_tokens": 13}}},
        {
            "type": "content_block_start", "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta", "index": 0,
            "delta": {"type": "text_delta", "text": "Provisional text"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {
                "type": "tool_use",
                "id": "tool-1",
                "name": "search_by_sections",
                "input": {},
            },
        },
        {
            "type": "content_block_delta", "index": 1,
            "delta": {
                "type": "input_json_delta", "partial_json": '{"sections":[',
            },
        },
        {
            "type": "content_block_delta", "index": 1,
            "delta": {
                "type": "input_json_delta", "partial_json": '"Section 2"]}',
            },
        },
        {"type": "content_block_stop", "index": 1},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 5},
        },
        {"type": "message_stop"},
    ]


def _final_turn_events():
    return [
        {"type": "message_start", "message": {"usage": {"input_tokens": 8}}},
        {
            "type": "content_block_start", "index": 0,
            "content_block": {"type": "text", "text": ""},
        },
        {
            "type": "content_block_delta", "index": 0,
            "delta": {"type": "text_delta", "text": "Final answer"},
        },
        {"type": "content_block_stop", "index": 0},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "end_turn"},
            "usage": {"output_tokens": 4},
        },
        {"type": "message_stop"},
    ]


def test_stream_query_parses_events_and_resets_tool_turn(streaming_client):
    client, db, bedrock = streaming_client
    db.instruction = "Be a researcher using doc.pdf and YYY.csv."
    bedrock.streams = iter([_tool_turn_events(), _final_turn_events()])

    response = client.post(
        "/api/v1/query/stream",
        json={"question": "What is in the documents?"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _parse_sse(response)
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "status"
    assert kinds.count("reset") == 1
    assert [payload for kind, payload in events if kind == "reset"] == [{}]
    reset_index = kinds.index("reset")
    text_after_reset = "".join(
        payload["text"]
        for kind, payload in events[reset_index + 1 :]
        if kind == "delta"
    )
    assert text_after_reset == "Final answer"
    assert any(
        kind == "delta" and payload == {"text": "Provisional text"}
        for kind, payload in events[:reset_index]
    )

    source_events = [payload for kind, payload in events if kind == "sources"]
    assert source_events == [{
        "sources": [{
            "filename": "source.pdf",
            "page": 8,
            "section": ["Section 2"],
            "chunk_index": 3,
        }]
    }]
    done = [payload for kind, payload in events if kind == "done"]
    assert len(done) == 1
    calls = done[0]["cost"]["calls"]
    token_counts = [
        (call["input_tokens"], call["output_tokens"]) for call in calls
    ]
    assert token_counts == [
        (13, 5),
        (8, 4),
    ]

    assert db.section_calls == [(["Section 2"], "test-user")]
    assert len(bedrock.requests) == 2
    assert all(
        db.instruction in request["system"] for request in bedrock.requests
    )
    final_messages = bedrock.requests[1]["messages"]
    assert any(
        block.get("tool_use_id") == "tool-1"
        for message in final_messages
        if isinstance(message.get("content"), list)
        for block in message["content"]
    )


def test_stream_query_reports_provider_failure_as_sse_error(streaming_client):
    client, _, bedrock = streaming_client

    def fail(**kwargs):
        raise RuntimeError("provider unavailable")

    bedrock.invoke_model_with_response_stream = fail
    response = client.post(
        "/api/v1/query/stream",
        json={"question": "What is in the documents?"},
    )

    assert response.status_code == 200
    events = _parse_sse(response)
    errors = [payload for kind, payload in events if kind == "error"]
    assert len(errors) == 1
    assert errors[0].get("message")
    assert not any(kind == "done" for kind, _ in events)


def test_stream_query_requires_authentication(monkeypatch):
    previous_overrides = api.app.dependency_overrides.copy()
    api.app.dependency_overrides.clear()
    api.app.dependency_overrides[api.get_runtime] = lambda: api.ApiRuntime(
        db_control=FakeDB([]), bedrock_client=FakeBedrockStream([])
    )
    try:
        with TestClient(api.app) as client:
            response = client.post(
                "/api/v1/query/stream",
                json={"question": "What is in the documents?"},
            )
        assert response.status_code == 401
    finally:
        api.app.dependency_overrides.clear()
        api.app.dependency_overrides.update(previous_overrides)


def test_regular_query_remains_json_compatible(streaming_client, monkeypatch):
    client, _, _ = streaming_client
    monkeypatch.setattr(
        api,
        "answer_question_with_sources",
        lambda question, db, bedrock, k, *, user_id: ("Legacy answer", []),
    )

    response = client.post(
        "/api/v1/query",
        json={"question": "What is in the documents?"},
    )

    assert response.status_code == 200
    body = response.json()
    assert body["answer"] == "Legacy answer"
    assert body["sources"] == []
    assert "cost" in body


@pytest.mark.parametrize("model_id", SONNET_MODELS)
def test_stream_respects_selected_model_and_request_usage(
    streaming_client, model_id
):
    client, _, bedrock = streaming_client
    bedrock.streams = iter([_final_turn_events()])
    response = client.post(
        "/api/v1/query/stream",
        json={"question": "What is in the documents?", "model_id": model_id},
    )
    done = dict(_parse_sse(response))["done"]
    assert bedrock.model_ids == [model_id]
    assert done["cost"]["model_id"] == model_id
    assert done["cost"]["calls"][0]["model_id"] == model_id


def test_stream_truncation_emits_error_not_done(streaming_client):
    client, _, bedrock = streaming_client
    bedrock.streams = iter([_final_turn_events()[:-1]])
    response = client.post(
        "/api/v1/query/stream",
        json={"question": "What is in the documents?"},
    )
    kinds = [kind for kind, _ in _parse_sse(response)]
    assert "delta" in kinds
    assert "error" in kinds
    assert "done" not in kinds


@pytest.mark.parametrize("model_id", SONNET_MODELS)
def test_stream_tracks_rewrite_embedding_and_selected_model(
    streaming_client, model_id
):
    client, db, bedrock = streaming_client
    bedrock.streams = iter([_final_turn_events()])
    rewrite_model_ids = []

    def rewrite(**kwargs):
        rewrite_model_ids.append(kwargs["modelId"])
        payload = {
            "content": [{"type": "text", "text": "standalone question"}],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 10, "output_tokens": 2},
        }
        return {"body": io.BytesIO(json.dumps(payload).encode())}

    def search(query, *, k, user_id):
        assert query == "standalone question"
        assert user_id == "test-user"
        tracker = current_tracker()
        assert tracker is not None
        tracker.embedding("amazon.titan-embed-text-v2:0", 3)
        return db.documents

    bedrock.invoke_model = rewrite
    db.similarity_search = search
    response = client.post(
        "/api/v1/query/stream",
        json={
            "question": "What is in the documents?",
            "model_id": model_id,
            "history": [
                {"role": "user", "content": "Earlier question"},
                {"role": "assistant", "content": "Earlier answer"},
            ],
        },
    )
    done = dict(_parse_sse(response))["done"]
    assert rewrite_model_ids == bedrock.model_ids == [model_id]
    assert [call["operation"] for call in done["cost"]["calls"]] == [
        "query_rewrite", "embedding", "generation",
    ]
    assert done["cost"]["complete"] is True
    assert bedrock.requests[0]["messages"][:2] == [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
    ]


def test_stream_sends_delta_before_completion_and_closes_on_disconnect():
    class OpenStream:
        closed = False

        def __iter__(self):
            yield from map(_bedrock_chunk, _final_turn_events()[:3])
            raise AssertionError("Should not read after client disconnect")

        def close(self):
            self.closed = True

    stream = OpenStream()

    class Bedrock:
        def invoke_model_with_response_stream(self, **kwargs):
            return {"body": stream}

    previous_overrides = api.app.dependency_overrides.copy()
    api.app.dependency_overrides[api.get_runtime] = lambda: api.ApiRuntime(
        db_control=FakeDB([]), bedrock_client=Bedrock()
    )
    api.app.dependency_overrides[api.get_current_user] = lambda: "test-user"
    sent = []

    async def exercise():
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/query/stream",
            "raw_path": b"/api/v1/query/stream",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
            "server": ("test", 80),
            "client": ("test", 1234),
        }
        body = json.dumps(
            {"question": "What is in the documents?"}
        ).encode()

        async def receive():
            return {"type": "http.request", "body": body, "more_body": False}

        async def send(message):
            if message["type"] == "http.response.body":
                sent.append(message.get("body", b""))
                if b"event: delta" in sent[-1]:
                    raise OSError("client disconnected")

        from starlette.requests import ClientDisconnect

        with pytest.raises(ClientDisconnect):
            await api.app(scope, receive, send)

    try:
        asyncio.run(exercise())
    finally:
        api.app.dependency_overrides.clear()
        api.app.dependency_overrides.update(previous_overrides)
    assert any(b"Final answer" in body for body in sent)
    assert stream.closed
