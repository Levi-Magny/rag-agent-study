"""API isolation using a real, temporary PostgreSQL schema and fake identities.

Assumes ``api.get_current_user`` returns the verified subject string, and the
API passes it as ``user_id`` to retrieval. Authentication itself is overridden
and is deliberately outside these tests' scope.
"""

import pytest
from fastapi import Header, HTTPException
from fastapi.testclient import TestClient
from langchain_core.documents import Document

from my_agent import api
from tests.test_user_isolation_db import db  # noqa: F401 - shared pytest fixture


@pytest.fixture
def client(db, tmp_path, monkeypatch):
    current_user_dependency = api.get_current_user

    def fake_user(authorization: str | None = Header(default=None)):
        if authorization not in ("Bearer alice", "Bearer bob"):
            raise HTTPException(status_code=401, detail="Invalid token")
        return authorization.removeprefix("Bearer ")

    def fake_load(path):
        return [Document(
            page_content=path.read_text(),
            metadata={"section": ["Shared heading"]},
        )]

    def fake_answer(question, db_control, bedrock, *, k, user_id, **kwargs):
        docs = db_control.similarity_search(question, k=k, user_id=user_id)
        return " | ".join(doc.page_content for doc in docs), docs

    monkeypatch.setattr(api, "settings", api.settings.model_copy(update={
        "upload_dir": tmp_path, "max_upload_size_bytes": 1024,
    }))
    monkeypatch.setattr(api, "load_and_chunk_file", fake_load)
    monkeypatch.setattr(api, "answer_question_with_sources", fake_answer)
    api.app.dependency_overrides[api.get_runtime] = lambda: api.ApiRuntime(
        db_control=db, bedrock_client=object()
    )
    api.app.dependency_overrides[current_user_dependency] = fake_user
    try:
        with TestClient(api.app) as test_client:
            yield test_client, tmp_path
    finally:
        api.app.dependency_overrides.pop(api.get_runtime, None)
        api.app.dependency_overrides.pop(current_user_dependency, None)


def upload(client, user, content, filename="same.csv"):
    response = client.post(
        "/api/v1/documents",
        headers={"Authorization": f"Bearer {user}"},
        files={"file": (filename, content.encode(), "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def test_upload_list_and_cross_user_delete(client):
    http, upload_dir = client
    alice = {"Authorization": "Bearer alice"}
    bob = {"Authorization": "Bearer bob"}
    alice_id = upload(http, "alice", "Alice private text")
    bob_id = upload(http, "bob", "Bob private text")
    assert alice_id != bob_id
    assert {d["id"] for d in http.get("/api/v1/documents", headers=alice).json()} == {alice_id}
    assert {d["id"] for d in http.get("/api/v1/documents", headers=bob).json()} == {bob_id}
    assert http.delete(f"/api/v1/documents/{bob_id}", headers=alice).status_code == 404
    assert len(list(upload_dir.rglob("same.csv"))) == 2
    assert {d["id"] for d in http.get("/api/v1/documents", headers=bob).json()} == {bob_id}
    assert http.delete(f"/api/v1/documents/{alice_id}", headers=alice).status_code == 200
    assert len(list(upload_dir.rglob("same.csv"))) == 1
    assert http.delete(f"/api/v1/documents/{bob_id}", headers=bob).status_code == 200
    assert not list(upload_dir.rglob("same.csv"))


def test_query_returns_only_requesting_users_content_and_sources(client):
    http, _ = client
    upload(http, "alice", "Alice private text", "alice.csv")
    upload(http, "bob", "Bob private text", "bob.csv")
    for user, expected, forbidden, filename in (
        ("alice", "Alice private text", "Bob private text", "alice.csv"),
        ("bob", "Bob private text", "Alice private text", "bob.csv"),
    ):
        response = http.post(
            "/api/v1/query",
            headers={"Authorization": f"Bearer {user}"},
            json={"question": "What is in the documents?", "k": 10},
        )
        assert response.status_code == 200, response.text
        assert response.json()["answer"] == expected
        assert forbidden not in response.text
        assert [source["filename"] for source in response.json()["sources"]] == [filename]


@pytest.mark.parametrize("method,path", [
    ("get", "/api/v1/documents"),
    ("post", "/api/v1/documents"),
    ("post", "/api/v1/query"),
    ("delete", "/api/v1/documents/" + "a" * 64),
    ("get", "/api/v1/instructions"),
    ("put", "/api/v1/instructions"),
    ("delete", "/api/v1/instructions"),
])
def test_protected_routes_reject_missing_identity(client, method, path):
    http, _ = client
    kwargs = {"json": {"question": "hello"}} if path.endswith("/query") else {}
    if method == "post" and path.endswith("/documents"):
        kwargs["files"] = {"file": ("sample.csv", b"private", "text/csv")}
    response = getattr(http, method)(path, **kwargs)
    assert response.status_code in (401, 403)


def test_instructions_are_isolated_and_replaceable(client):
    http, _ = client
    alice = {"Authorization": "Bearer alice"}
    bob = {"Authorization": "Bearer bob"}
    path = "/api/v1/instructions"
    assert http.put(path, headers=alice, json={"content": "Alice"}).status_code == 200
    assert http.get(path, headers=bob).json() == {"content": None}
    assert http.put(path, headers=bob, json={"content": "Bob"}).status_code == 200
    assert http.put(path, headers=alice, json={"content": "Updated"}).status_code == 200
    assert http.delete(path, headers=bob).status_code == 204
    assert http.get(path, headers=alice).json() == {"content": "Updated"}
    assert http.get(path, headers=bob).json() == {"content": None}


def test_signed_token_drives_real_api_ownership(db, tmp_path, monkeypatch):
    from cryptography.hazmat.primitives.asymmetric import rsa

    from my_agent import auth
    from tests.test_auth import CLIENT_ID, ISSUER, OTHER_ISSUER, make_token

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    auth_settings = auth.get_settings().model_copy(update={
        "cognito_issuer": ISSUER,
        "cognito_client_id": CLIENT_ID,
        "cognito_audience": None,
    })
    monkeypatch.setattr(auth, "get_settings", lambda: auth_settings)
    monkeypatch.setattr(auth, "_fetch_jwks", lambda issuer: {
        "key-0": key.public_key()
    })
    auth._cache.clear()
    monkeypatch.setattr(api, "settings", api.settings.model_copy(update={
        "upload_dir": tmp_path,
    }))
    monkeypatch.setattr(api, "load_and_chunk_file", lambda path: [
        Document(page_content=path.read_text(), metadata={})
    ])
    api.app.dependency_overrides[api.get_runtime] = lambda: api.ApiRuntime(
        db_control=db, bedrock_client=object()
    )
    try:
        alice_token = make_token(key, overrides={"sub": "alice"})
        bob_token = make_token(key, overrides={"sub": "bob"})
        with TestClient(api.app) as http:
            response = http.post(
                "/api/v1/documents",
                headers={"Authorization": f"Bearer {alice_token}"},
                files={"file": ("sample.csv", b"Alice private", "text/csv")},
            )
            assert response.status_code == 201
            source_id = response.json()["id"]
            response = http.get("/api/v1/documents", headers={
                "Authorization": f"Bearer {bob_token}", "X-User-Id": "alice",
            })
            assert response.json() == []
            response = http.delete(f"/api/v1/documents/{source_id}", headers={
                "Authorization": f"Bearer {bob_token}", "X-User-Id": "alice",
            })
            assert response.status_code == 404
            response = http.get("/api/v1/documents", headers={
                "Authorization": f"Bearer {alice_token}", "X-User-Id": "bob",
            })
            assert [document["id"] for document in response.json()] == [source_id]
            auth_settings.cognito_issuer = OTHER_ISSUER
            other_pool_token = make_token(key, overrides={
                "iss": OTHER_ISSUER, "sub": "alice",
            })
            response = http.get("/api/v1/documents", headers={
                "Authorization": f"Bearer {other_pool_token}",
            })
            assert response.json() == []
            response = http.delete(f"/api/v1/documents/{source_id}", headers={
                "Authorization": f"Bearer {other_pool_token}",
            })
            assert response.status_code == 404
    finally:
        api.app.dependency_overrides.pop(api.get_runtime, None)
        auth._cache.clear()
