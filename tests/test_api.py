from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from my_agent.api import ApiRuntime, app, get_current_user, get_runtime
from my_agent.db_control import EmbeddingDBControl, source_id_for_path


class FakeDB(EmbeddingDBControl):
    def __init__(self):
        self.documents: list[dict] = []
        self.paths: dict[str, str] = {}
        self.instructions: dict[str, str] = {}

    def get_user_instruction(self, user_id: str) -> str | None:
        return self.instructions.get(user_id)

    def set_user_instruction(self, user_id: str, content: str) -> None:
        self.instructions[user_id] = content

    def delete_user_instruction(self, user_id: str) -> None:
        self.instructions.pop(user_id, None)

    def replace_document(self, source_path: str | Path, chunks: list[Document], *, user_id: str) -> list[str]:
        assert user_id == "test-user"
        source_id = source_id_for_path(source_path)
        self.paths[source_id] = str(source_path)
        self.documents.append(
            {
                "id": source_id,
                "filename": chunks[0].metadata["_filename"],
                "chunk_count": len(chunks),
                "status": "indexed",
            }
        )
        return ["chunk-id"]

    def list_documents(self, *, user_id: str) -> list[dict]:
        assert user_id == "test-user"
        return self.documents

    def get_document_storage_path(self, source_id: str, *, user_id: str) -> str | None:
        assert user_id == "test-user"
        return self.paths.get(source_id)

    def delete_document(self, source_id: str, *, user_id: str) -> bool:
        assert user_id == "test-user"
        self.documents = [
            document for document in self.documents if document["id"] != source_id
        ]
        return self.paths.pop(source_id, None) is not None

    def status(self) -> dict:
        return {
            "connected": True,
            "vector_extension": True,
            "row_count": len(self.documents),
            "sample_row": {"chunk_content": "private document text"},
        }


@pytest.fixture
def api_client(tmp_path, monkeypatch):
    from my_agent import api

    fake_db = FakeDB()
    runtime = ApiRuntime(db_control=fake_db, bedrock_client=object())
    monkeypatch.setattr(
        api,
        "settings",
        api.settings.model_copy(
            update={"upload_dir": tmp_path, "max_upload_size_bytes": 128}
        ),
    )

    def fake_load(path: Path) -> list[Document]:
        assert path.is_file()
        return [Document(page_content="sample content", metadata={})]

    monkeypatch.setattr(
        api,
        "load_and_chunk_file",
        fake_load,
    )
    app.dependency_overrides[get_runtime] = lambda: runtime
    app.dependency_overrides[get_current_user] = lambda: "test-user"
    with TestClient(app) as client:
        yield client, fake_db, tmp_path
    app.dependency_overrides.clear()


def test_health_does_not_return_document_content(api_client):
    client, _, _ = api_client

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "database": {
            "connected": True,
            "vector_extension": True,
        },
    }


def test_health_failure_returns_safe_unavailable_details(api_client):
    client, fake_db, _ = api_client
    sensitive_error = "connection failed for postgresql://user:secret@db/private"
    fake_db.status = lambda: {
        "connected": False,
        "vector_extension": False,
        "error": sensitive_error,
    }

    response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.json() == {
        "detail": {
            "status": "unavailable",
            "database": {
                "connected": False,
                "vector_extension": False,
            },
        }
    }
    assert sensitive_error not in response.text


def test_database_health_failure_logs_no_exception_message(caplog):
    import logging

    from my_agent.db_control import EmbeddingDBControl

    class FailingEngine:
        def connect(self):
            raise RuntimeError("password=secret; customer document text")

    db_control = object.__new__(EmbeddingDBControl)
    db_control.engine = FailingEngine()

    with caplog.at_level(logging.WARNING, logger="my_agent.db_control"):
        result = db_control.status()

    assert result["connected"] is False
    assert result["error"] == "password=secret; customer document text"
    assert "RuntimeError" in caplog.text
    assert "password=secret" not in caplog.text
    assert "customer document text" not in caplog.text


def test_upload_list_and_delete_document(api_client):
    client, _, upload_dir = api_client

    upload = client.post(
        "/api/v1/documents",
        files={"file": ("sample.csv", b"name\nAda\n", "text/csv")},
    )

    assert upload.status_code == 201
    uploaded = upload.json()
    assert uploaded["filename"] == "sample.csv"
    assert uploaded["chunk_count"] == 1

    listed = client.get("/api/v1/documents")
    assert [document["id"] for document in listed.json()] == [uploaded["id"]]

    deleted = client.delete(f"/api/v1/documents/{uploaded['id']}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True, "file_removed": True}
    assert not list(upload_dir.rglob("sample.csv"))


def test_upload_rejects_unsupported_document_types(api_client):
    client, _, _ = api_client

    response = client.post(
        "/api/v1/documents",
        files={"file": ("script.py", b"print('no')", "text/x-python")},
    )

    assert response.status_code == 415


def test_upload_rejects_oversized_file_and_cleans_partial_upload(api_client):
    client, _, upload_dir = api_client

    response = client.post(
        "/api/v1/documents",
        files={"file": ("sample.csv", b"x" * 129, "text/csv")},
    )

    assert response.status_code == 413
    assert not list(upload_dir.rglob("sample.csv"))


def test_query_returns_source_citations(api_client, monkeypatch):
    from my_agent import api

    client, _, _ = api_client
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
    def fake_answer(question, db, bedrock, k, *, user_id):
        assert user_id == "test-user"
        assert question == "What does the source say?"
        assert isinstance(db, FakeDB)
        assert bedrock is not None
        assert k == 3
        return "Grounded answer", [document]

    monkeypatch.setattr(api, "answer_question_with_sources", fake_answer)

    response = client.post(
        "/api/v1/query",
        json={"question": "What does the source say?", "k": 3},
    )

    assert response.status_code == 200
    body = response.json()
    cost = body.pop("cost")
    assert body == {
        "answer": "Grounded answer",
        "sources": [
            {
                "filename": "source.pdf",
                "page": 8,
                "section": ["Section 2"],
                "chunk_index": 3,
            }
        ],
    }
    assert cost["model_id"] == api.settings.bedrock_model_id
    assert cost["region"] == api.settings.aws_region
    assert cost["complete"] is False
    assert cost["estimated_cost_usd"] is None
    assert cost["calls"] == []
    assert "claude_usage_not_observed" in cost["incomplete_reasons"]
    assert "embedding_usage_not_observed" in cost["incomplete_reasons"]


def test_query_rejects_empty_question(api_client):
    client, _, _ = api_client

    response = client.post("/api/v1/query", json={"question": ""})

    assert response.status_code == 422


def test_instruction_lifecycle_and_query(api_client, monkeypatch):
    from my_agent import api

    client, db, _ = api_client
    assert client.get("/api/v1/instructions").json() == {"content": None}
    text = "Be a researcher; use doc.pdf and YYY.csv."
    assert client.put(
        "/api/v1/instructions", json={"content": text}
    ).json() == {"content": text}
    assert client.get("/api/v1/instructions").json() == {"content": text}
    updated = "Follow the research plan."
    assert client.put(
        "/api/v1/instructions", json={"content": updated}
    ).json() == {"content": updated}

    def fake_answer(question, db, bedrock, *, k, user_id, user_instruction):
        assert user_id == "test-user"
        assert user_instruction == updated
        return "answer", []

    monkeypatch.setattr(api, "answer_question_with_sources", fake_answer)
    assert client.post(
        "/api/v1/query", json={"question": "Question?"}
    ).status_code == 200
    assert client.delete("/api/v1/instructions").status_code == 204
    assert db.get_user_instruction("test-user") is None
    assert client.get("/api/v1/instructions").json() == {"content": None}


def test_instructions_are_scoped_to_authenticated_identity(api_client):
    client, _, _ = api_client
    path = "/api/v1/instructions"
    assert client.put(path, json={"content": "Alice"}).status_code == 200
    app.dependency_overrides[get_current_user] = lambda: "other-user"
    assert client.get(path).json() == {"content": None}
    assert client.put(path, json={"content": "Bob"}).status_code == 200
    assert client.delete(path).status_code == 204
    app.dependency_overrides[get_current_user] = lambda: "test-user"
    assert client.get(path).json() == {"content": "Alice"}


@pytest.mark.parametrize("content", ["", "  \n", "x" * 10001])
def test_instruction_rejects_invalid_content(api_client, content):
    client, _, _ = api_client
    response = client.put(
        "/api/v1/instructions", json={"content": content}
    )
    assert response.status_code == 422


def test_query_passes_client_history(api_client, monkeypatch):
    from my_agent import api

    client, _, _ = api_client
    history = [
        {"role": "user", "content": "What is the plan?"},
        {"role": "assistant", "content": "A migration."},
    ]

    def fake_answer(question, db, bedrock, k, history, *, user_id):
        assert user_id == "test-user"
        assert question == "When?"
        assert history == [
            {"role": "user", "content": "What is the plan?"},
            {"role": "assistant", "content": "A migration."},
        ]
        return "Tomorrow", []

    monkeypatch.setattr(api, "answer_question_with_sources", fake_answer)
    response = client.post(
        "/api/v1/query", json={"question": "When?", "history": history}
    )
    assert response.status_code == 200
    body = response.json()
    cost = body.pop("cost")
    assert body == {"answer": "Tomorrow", "sources": []}
    assert cost["model_id"] == api.settings.bedrock_model_id
    assert cost["region"] == api.settings.aws_region
    assert cost["complete"] is False
    assert cost["estimated_cost_usd"] is None
    assert cost["calls"] == []
    assert "claude_usage_not_observed" in cost["incomplete_reasons"]
    assert "embedding_usage_not_observed" in cost["incomplete_reasons"]


@pytest.mark.parametrize(
    "history",
    [
        [{"role": "system", "content": "instructions"}],
        [{"role": "assistant", "content": "answer"}],
        [{"role": "user", "content": "unfinished"}],
        [
            {"role": "user", "content": "first"},
            {"role": "user", "content": "second"},
        ],
        [{"role": "user", "content": ""}],
    ],
)
def test_query_rejects_invalid_history(api_client, history):
    client, _, _ = api_client
    response = client.post(
        "/api/v1/query", json={"question": "Question?", "history": history}
    )
    assert response.status_code == 422
