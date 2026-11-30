"""PostgreSQL isolation checks.

Set TEST_DATABASE_URL to a disposable PostgreSQL database with pgvector installed.
Each run creates and drops its own schema; no existing tables are modified.
The expected ownership contract is an explicit ``user_id`` keyword.
"""

import os
import uuid

import pytest
from langchain_core.documents import Document
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError

from my_agent.db_control import Base, EMBEDDING_DIM, EmbeddingDBControl, source_id_for_path
from my_agent.tools.db_tools import create_search_by_sections_tool


class ConstantEmbeddings:
    """Make both users' chunks equally relevant without an external service."""

    def embed_documents(self, texts):
        return [[1.0] + [0.0] * (EMBEDDING_DIM - 1) for _ in texts]

    def embed_query(self, query):
        return [1.0] + [0.0] * (EMBEDDING_DIM - 1)


@pytest.fixture
def db():
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run PostgreSQL isolation tests")
    schema = f"test_isolation_{uuid.uuid4().hex}"
    admin = create_engine(url)
    with admin.begin() as conn:
        conn.execute(text(f'CREATE SCHEMA "{schema}"'))
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
    try:
        # With public in search_path, checkfirst could find the real table
        # there and silently skip creating the isolated test table.
        Base.metadata.create_all(engine, checkfirst=False)
        control = object.__new__(EmbeddingDBControl)
        control.engine = engine
        control.embeddings = ConstantEmbeddings()
        control.model_name = "test"
        control.connection = url
        yield control
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin.dispose()


@pytest.fixture
def two_users(db, tmp_path):
    a_path, b_path = tmp_path / "a" / "same.csv", tmp_path / "b" / "same.csv"
    a_id, b_id = source_id_for_path(a_path), source_id_for_path(b_path)
    for user, path, content in (
        ("alice", a_path, "Alice private text"),
        ("bob", b_path, "Bob private text"),
    ):
        db.replace_document(
            path,
            [Document(page_content=content, metadata={
                "_filename": "same.csv",
                "section": ["Shared heading"],
            })],
            user_id=user,
        )
    return db, a_path, b_path, a_id, b_id


def test_list_storage_path_and_delete_are_scoped(two_users):
    db, _, b_path, a_id, b_id = two_users
    assert {d["id"] for d in db.list_documents(user_id="alice")} == {a_id}
    assert {d["id"] for d in db.list_documents(user_id="bob")} == {b_id}
    assert db.get_document_storage_path(b_id, user_id="alice") is None
    assert not db.delete_document(b_id, user_id="alice")
    assert db.get_document_storage_path(b_id, user_id="bob") == str(b_path)
    assert {d["id"] for d in db.list_documents(user_id="bob")} == {b_id}
    assert db.delete_document(a_id, user_id="alice")
    assert db.list_documents(user_id="alice") == []
    assert {d["id"] for d in db.list_documents(user_id="bob")} == {b_id}


def test_vector_search_and_sections_exclude_other_user(two_users):
    db, _, _, _, _ = two_users
    for user, expected, forbidden in (
        ("alice", "Alice private text", "Bob private text"),
        ("bob", "Bob private text", "Alice private text"),
    ):
        results = db.similarity_search("same vector", k=10, user_id=user)
        assert [d.page_content for d in results] == [expected]
        sections = db.get_chunks_by_sections(["Shared heading"], user_id=user)
        assert [d.page_content for d in sections] == [expected]
        tool = create_search_by_sections_tool(db, user_id=user)
        output = tool.execute(sections=["Shared heading"])
        assert expected in output
        assert forbidden not in output


def test_replacement_cannot_erase_another_users_source(two_users):
    db, _, b_path, _, b_id = two_users
    # Supplying an existing source path must not delete or overwrite another
    # user's rows, even if source IDs are derived only from that path.
    try:
        db.replace_document(
            b_path,
            [Document(page_content="Alice replacement", metadata={"_filename": "same.csv"})],
            user_id="alice",
        )
    except (ValueError, PermissionError, IntegrityError):
        pass
    assert {d["id"] for d in db.list_documents(user_id="bob")} == {b_id}
    assert [d.page_content for d in db.similarity_search("q", k=10, user_id="bob")] == [
        "Bob private text"
    ]


def test_delete_all_documents_removes_legacy_and_owned_rows(two_users, tmp_path):
    db, _, _, a_id, b_id = two_users
    legacy = tmp_path / "legacy.csv"
    db.replace_document(
        legacy,
        [Document(page_content="Legacy secret", metadata={"section": ["Shared heading"]})],
    )
    assert [doc.page_content for doc in db.similarity_search("q")] == [
        "Legacy secret"
    ]
    assert "Legacy secret" not in [
        doc.page_content for doc in db.similarity_search("q", user_id="alice")
    ]
    assert {d["id"] for d in db.list_documents(user_id="alice")} == {a_id}
    assert {d["id"] for d in db.list_documents(user_id="bob")} == {b_id}
    assert db.delete_all_documents() == 3
    assert db.list_documents() == []
    assert db.list_documents(user_id="alice") == []
    assert db.list_documents(user_id="bob") == []


def test_old_owner_collision_never_grants_access(two_users):
    db, a_path, _, a_id, _ = two_users
    with db.engine.begin() as conn:
        conn.execute(
            text("UPDATE embeddings SET owner_format = NULL WHERE source_id = :id"),
            {"id": a_id},
        )
    assert db.list_documents(user_id="alice") == []
    assert db.similarity_search("q", user_id="alice") == []
    assert db.get_chunks_by_sections("Shared heading", user_id="alice") == []
    assert db.get_document_storage_path(a_id, user_id="alice") is None
    assert not db.delete_document(a_id, user_id="alice")
    with pytest.raises(IntegrityError):
        db.replace_document(
            a_path, [Document(page_content="Replacement")], user_id="alice"
        )
    with db.engine.connect() as conn:
        assert conn.execute(
            text("SELECT chunk_content FROM embeddings WHERE source_id = :id"),
            {"id": a_id},
        ).scalar_one() == "Alice private text"


def test_agent_section_tool_is_scoped_across_rounds(two_users):
    from my_agent.my_rag import answer_question_with_sources
    from tests.test_conversation import FakeBedrock

    db, _, _, _, _ = two_users
    tool_call = {
        "type": "tool_use", "id": "tool-1", "name": "search_by_sections",
        "input": {"sections": ["Shared heading"]},
    }
    client = FakeBedrock([
        {"stop_reason": "tool_use", "content": [tool_call]},
        {"stop_reason": "tool_use", "content": [{**tool_call, "id": "tool-2"}]},
        {"stop_reason": "end_turn", "content": [{"type": "text", "text": "done"}]},
    ])
    _, sources = answer_question_with_sources("q", db, client, user_id="alice")
    assert [doc.page_content for doc in sources] == ["Alice private text"]
    for body in client.bodies:
        payload = str(body)
        assert "Bob private text" not in payload
    for body in client.bodies[1:]:
        assert "Alice private text" in str(body)
