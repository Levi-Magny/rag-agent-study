"""HTTP API for uploading, managing, and querying indexed documents."""

import contextvars
import json
import logging
import re
import uuid
from collections.abc import AsyncGenerator, Iterator
from contextlib import closing
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import anyio
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from my_agent.auth import get_current_user
from my_agent.config import get_settings
from my_agent.db_control import EmbeddingDBControl, source_id_for_path
from my_agent.embeddings import LoggedBedrockEmbeddings
from my_agent.ingestion import SUPPORTED_EXTENSIONS, load_and_chunk_file
from my_agent.my_rag import (
    answer_question_with_sources,
    build_bedrock_runtime_client,
    stream_question_with_sources,
)
from my_agent.pricing import MODELS, catalog, track_query

settings = get_settings()
logger = logging.getLogger(__name__)


@dataclass
class ApiRuntime:
    """Dependencies shared by API routes."""

    db_control: EmbeddingDBControl
    bedrock_client: Any


@lru_cache
def get_runtime() -> ApiRuntime:
    """Create and return the API runtime with shared dependencies."""
    bedrock_client = build_bedrock_runtime_client()
    embeddings = LoggedBedrockEmbeddings(
        model_id=settings.embedding_model_id,
        client=bedrock_client,
    )
    return ApiRuntime(
        db_control=EmbeddingDBControl(
            embeddings=embeddings,
            model_name=settings.embedding_model_id,
        ),
        bedrock_client=bedrock_client,
    )


class DocumentResponse(BaseModel):
    """Response model for a document, including its metadata and status."""

    id: str
    filename: str
    chunk_count: int
    status: str


class UploadResponse(DocumentResponse):
    """Response model for an uploaded document."""

    pass


class HistoryMessage(BaseModel):
    """One prior user or assistant message supplied by the client."""

    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=10_000)


class QuestionRequest(BaseModel):
    """Request model for asking a question with optional top-k retrieval."""

    question: str = Field(min_length=1, max_length=10_000)
    k: int = Field(default=7, ge=1, le=20)
    history: list[HistoryMessage] = Field(default_factory=list, max_length=100)
    model_id: str | None = None

    @model_validator(mode="after")
    def validate_history(self) -> "QuestionRequest":
        """Require complete alternating exchanges before the new question."""
        if self.model_id is not None and self.model_id not in MODELS:
            raise ValueError("model_id must be a model from /api/v1/models")
        for index, message in enumerate(self.history):
            expected = "user" if index % 2 == 0 else "assistant"
            if message.role != expected:
                raise ValueError("history must alternate user and assistant")
        if len(self.history) % 2:
            raise ValueError("history must end with an assistant message")
        return self


class SourceCitation(BaseModel):
    """Model representing a source citation for an answer."""

    filename: str
    page: int | None = None
    section: list[str] | str | None = None
    chunk_index: int | None = None


class QuestionResponse(BaseModel):
    """Response model for a question, including the answer and its sources."""

    answer: str
    sources: list[SourceCitation]
    cost: dict[str, Any]


class InstructionInput(BaseModel):
    """Instruction text supplied by an authenticated user."""

    content: str = Field(min_length=1, max_length=10_000)

    @field_validator("content")
    @classmethod
    def validate_content(cls, content: str) -> str:
        """Reject whitespace-only instructions."""
        if not content.strip():
            raise ValueError("content must not be blank")
        return content


class InstructionResponse(BaseModel):
    """Current instruction, or null when none has been saved."""

    content: str | None


router = APIRouter(prefix="/api/v1")


@router.get("/instructions", response_model=InstructionResponse)
def get_instruction(
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> InstructionResponse:
    """Return the authenticated user's saved instruction."""
    return InstructionResponse(
        content=runtime.db_control.get_user_instruction(user_id)
    )


@router.put("/instructions", response_model=InstructionResponse)
def put_instruction(
    instruction: InstructionInput,
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> InstructionResponse:
    """Create or replace the authenticated user's saved instruction."""
    runtime.db_control.set_user_instruction(user_id, instruction.content)
    return InstructionResponse(content=instruction.content)


@router.delete("/instructions", status_code=204)
def delete_instruction(
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> None:
    """Remove the authenticated user's saved instruction."""
    runtime.db_control.delete_user_instruction(user_id)


@router.get("/models")
def list_models() -> dict[str, Any]:
    """List selectable Claude profiles and their verified price snapshot."""
    return catalog()


@router.get("/health")
def health(runtime: ApiRuntime = Depends(get_runtime)) -> dict[str, Any]:
    """Check the health of the API and its database connection.

    Args:
        runtime: The API runtime containing shared dependencies.

    Returns:
        A dictionary containing the status of the API and its database connection.
    """
    result = runtime.db_control.status()
    database_status: dict[str, bool | int] = {
        "connected": bool(result.get("connected")),
        "vector_extension": bool(result.get("vector_extension")),
    }
    if not all(database_status[key] for key in ("connected", "vector_extension")):
        raise HTTPException(
            status_code=503,
            detail={
                "status": "unavailable",
                "database": database_status,
            },
        )
    return {"status": "ok", "database": database_status}


@router.post("/documents", response_model=UploadResponse, status_code=201)
def upload_document(
    file: UploadFile = File(...),
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> UploadResponse:
    """Upload a document and return its upload response.

    Args:
        file: The file to be uploaded.
        runtime: The API runtime containing shared dependencies.

    Returns:
        An UploadResponse object containing the status and metadata of the uploaded document.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="A filename is required")

    filename = file.filename.replace("\\", "/").rsplit("/", 1)[-1].strip()
    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        allowed = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise HTTPException(
            status_code=415,
            detail=f"Unsupported document type. Supported extensions: {allowed}",
        )
    if not filename or filename in {".", ".."}:
        raise HTTPException(status_code=400, detail="A valid filename is required")

    upload_root = settings.upload_dir.expanduser().resolve() / "_api_owned"
    upload_directory = upload_root / uuid.uuid4().hex
    upload_directory.mkdir(parents=True, exist_ok=False)
    destination = upload_directory / filename
    indexed = False

    try:
        uploaded_size = 0
        with destination.open("wb") as target:
            while content := file.file.read(64 * 1024):
                uploaded_size += len(content)
                if uploaded_size > settings.max_upload_size_bytes:
                    raise HTTPException(
                        status_code=413,
                        detail=f"File exceeds the {settings.max_upload_size_bytes}-byte upload limit",
                    )
                target.write(content)

        try:
            chunks = load_and_chunk_file(destination)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        for chunk in chunks:
            chunk.metadata["_filename"] = filename
            chunk.metadata["workspace_id"] = "default"
        runtime.db_control.replace_document(destination, chunks, user_id=user_id)
        indexed = True
    finally:
        if not indexed:
            destination.unlink(missing_ok=True)
            upload_directory.rmdir()

    return UploadResponse(
        id=source_id_for_path(destination),
        filename=filename,
        chunk_count=len(chunks),
        status="indexed",
    )


@router.get("/documents", response_model=list[DocumentResponse])
def list_documents(
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> list[DocumentResponse]:
    """List all documents stored in the database.

    Args:
        runtime: The API runtime containing shared dependencies.

    Returns:
        A list of DocumentResponse objects representing the stored documents.
    """
    return [
        DocumentResponse.model_validate(document)
        for document in runtime.db_control.list_documents(user_id=user_id)
    ]


@router.delete("/documents/{source_id}")
def delete_document(
    source_id: str,
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> dict[str, bool]:
    """Delete a document by its source ID.

    Args:
        source_id: The identifier of the document to be deleted.
        runtime: The API runtime containing shared dependencies.

    Returns:
        A dictionary indicating whether the document was deleted and if the associated file was removed.
    """
    if not re.fullmatch(r"[0-9a-f]{64}", source_id):
        raise HTTPException(status_code=422, detail="Invalid document identifier")

    stored_path = runtime.db_control.get_document_storage_path(
        source_id, user_id=user_id
    )
    if not runtime.db_control.delete_document(source_id, user_id=user_id):
        raise HTTPException(status_code=404, detail="Document not found")

    removed_file = False
    if stored_path:
        upload_root = (
            settings.upload_dir.expanduser().resolve() / "_api_owned"
        )
        stored_file = Path(stored_path).resolve()
        if stored_file.is_relative_to(upload_root) and stored_file.is_file():
            stored_file.unlink()
            removed_file = True
            stored_file.parent.rmdir()

    return {"deleted": True, "file_removed": removed_file}


@router.post("/query", response_model=QuestionResponse)
def query_documents(
    request: QuestionRequest,
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> QuestionResponse:
    """Query documents with a question and return the answer with sources.

    Args:
        request: The question request containing the question and optional top-k retrieval.
        runtime: The API runtime containing shared dependencies.

    Returns:
        A QuestionResponse object containing the answer and its sources.
    """
    kwargs: dict[str, Any] = {"k": request.k, "user_id": user_id}
    instruction = runtime.db_control.get_user_instruction(user_id)
    if instruction is not None:
        kwargs["user_instruction"] = instruction
    if request.history:
        kwargs["history"] = [
            message.model_dump() for message in request.history
        ]
    with track_query(request.model_id or settings.bedrock_model_id, settings.aws_region) as usage:
        answer, documents = answer_question_with_sources(
            request.question, runtime.db_control, runtime.bedrock_client, **kwargs
        )
    return QuestionResponse(
        answer=answer, sources=_source_citations(documents), cost=usage.report()
    )


def _source_citations(documents: list) -> list[SourceCitation]:
    """Convert retrieved documents into the API's citation format."""
    sources = []
    for document in documents:
        metadata = document.metadata
        origin = metadata.get("dl_meta", {}).get("origin", {})
        section = metadata.get("dl_meta", {}).get("headings") or metadata.get("section")
        sources.append(
            SourceCitation(
                filename=metadata.get("_filename")
                or metadata.get("source_filename")
                or origin.get("filename")
                or "Unknown file",
                page=origin.get("page_no"),
                section=section,
                chunk_index=metadata.get("_chunk_index"),
            )
        )
    return sources


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _query_events(
    request: QuestionRequest, user_id: str, runtime: ApiRuntime
) -> Iterator[str]:
    """Generate SSE frames in a single request-local context."""
    history = [message.model_dump() for message in request.history]
    with track_query(
        request.model_id or settings.bedrock_model_id, settings.aws_region
    ) as usage:
        try:
            instruction = runtime.db_control.get_user_instruction(user_id)
            kwargs: dict[str, Any] = {}
            if instruction is not None:
                kwargs["user_instruction"] = instruction
            stream = stream_question_with_sources(
                request.question, runtime.db_control, runtime.bedrock_client,
                k=request.k, history=history, user_id=user_id,
                **kwargs,
            )
            with closing(stream):
                for event, data in stream:
                    if event == "sources":
                        data = {
                            "sources": [
                                source.model_dump()
                                for source in _source_citations(data)
                            ]
                        }
                    yield _sse(event, data)
            yield _sse("done", {"cost": usage.report()})
        except Exception as exc:
            logger.warning(
                "query_stream_failed error_type=%s", type(exc).__name__
            )
            yield _sse("error", {"message": "Query streaming failed."})


class _QueryStreamingResponse(StreamingResponse):
    """Close the query iterator when the response ends or disconnects."""

    def __init__(self, frames: AsyncGenerator[str, None]) -> None:
        self._frames = frames
        super().__init__(
            frames,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await self._frames.aclose()


@router.post("/query/stream")
async def stream_query_documents(
    request: QuestionRequest,
    user_id: str = Depends(get_current_user),
    runtime: ApiRuntime = Depends(get_runtime),
) -> StreamingResponse:
    """Stream provisional answer text, sources and final usage over SSE."""
    events = _query_events(request, user_id, runtime)
    context = contextvars.copy_context()

    async def frames() -> AsyncGenerator[str, None]:
        try:
            while True:
                frame = await anyio.to_thread.run_sync(
                    context.run, next, events, None
                )
                if frame is None:
                    break
                yield frame
        finally:
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(context.run, events.close)

    return _QueryStreamingResponse(frames())


app = FastAPI(title="RAG Agent API", version="0.1.0")
app.include_router(router)
