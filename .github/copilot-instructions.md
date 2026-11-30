# RAG Agent Project Instructions

## Project status

This repository currently contains the Python RAG core and a command-line
entry point. A user interface, HTTP backend, user-facing file upload flow,
instruction management, skill management, and MCP integrations are roadmap
features unless explicitly implemented in the relevant task.

The project currently:

- Loads structured PDF and DOCX content with Docling.
- Splits documents into chunks with LangChain.
- Generates embeddings with Amazon Titan through AWS Bedrock.
- Stores embeddings in PostgreSQL with pgvector using SQLAlchemy.
- Manages database schema changes through Alembic.
- Retrieves relevant chunks using cosine distance.
- Generates answers with Claude through AWS Bedrock.
- Exposes internal agent tools through `ToolRegistry`.

## Architecture

- `src/my_agent/loaders.py`: PDF and DOCX loading.
- `src/my_agent/chunker.py`: metadata enrichment and chunk construction.
- `src/my_agent/db_control.py`: pgvector persistence and retrieval.
- `src/my_agent/config.py`: centralized environment configuration.
- `src/my_agent/my_rag.py`: RAG orchestration and CLI entry point.
- `src/my_agent/tools/`: agent tool definitions and registration.
- `alembic/`: database migrations.
- `tests/`: automated tests.

Keep ingestion, retrieval, persistence, tool execution, and model invocation
separate. Prefer extending existing abstractions instead of introducing
provider-specific logic into unrelated modules.

## Development rules

- Use Python 3.11 or newer.
- Use `uv` for dependency and command management.
- Preserve type hints and Google-style docstrings.
- Keep environment configuration in `Settings`; do not read environment
  variables ad hoc.
- Never commit credentials, `.env` files, AWS credentials, or database
  passwords.
- Preserve Docling metadata, especially origin, page, and heading information.
- Keep embedding dimensions compatible with the configured model and database
  column type.
- Do not silently replace operational errors with success-shaped responses.
- Do not change destructive commands or deletion behavior without explicit
  confirmation in the affected interface.

## Database rules

The schema is owned by Alembic. Do not create production tables automatically
from SQLAlchemy models.

After changing ORM schema:

1. Generate a migration.
2. Review the generated migration.
3. Apply it and verify the result.

```bash
uv run alembic revision --autogenerate -m "describe the change"
uv run alembic upgrade head
```

Reindexing one source must preserve unrelated indexed documents.
`--reset-and-index` is destructive because it removes all embeddings.

## Tests and validation

Run focused tests while developing:

```bash
uv run pytest tests/test_chunker.py
uv run pytest tests/test_db_control.py
uv run pytest tests/test_tools.py
```

Run the full suite before completing cross-cutting changes:

```bash
uv run pytest
```

Add focused tests for behavior changes. Tests for database control should avoid
requiring a real database unless integration behavior is the subject of the
test.

## Future components

When implementing a UI, backend, skills, instructions, or MCP support:

- Treat them as separate architectural concerns.
- Define contracts and validation at their boundaries.
- Keep provider-specific clients behind adapters.
- Add tests for the integration boundary.
- Document the new component and setup commands in the relevant README.
- Do not add UI or backend dependencies to the Python RAG core unnecessarily.

## Database container

When a task requires the local PostgreSQL/pgvector database, follow the
[setup guide](../../SETUP.md) and run commands from the repository root:

1. If `.env` does not exist, copy `.env.example` to `.env` and review its settings;
   never overwrite an existing `.env`.
2. Start the database with `docker compose up -d pgvector` and check its status
   with `docker compose ps`. Wait until `pgvector` is healthy before using it.
3. If the task requires the application schema, run `uv run alembic upgrade head`.

If Docker or the database fails to start, report the error and consult the setup
guide. Do not remove the database volume or reset its data without explicit approval.

When finished with the database, stop it with:

```bash
docker compose down
```