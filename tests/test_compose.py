"""Focused checks for the optional containerized API configuration."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def compose_config(tmp_path: Path, *args: str) -> dict:
    """Render Compose without reading the developer's service env file."""
    if not shutil.which("docker"):
        pytest.skip("Docker Compose is not installed")
    env_file = tmp_path / "compose.env"
    env_file.write_text("POSTGRES_PORT=5544\nUPLOAD_DIR=custom-uploads\n")
    environment = {"PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    result = subprocess.run(
        [
            "docker", "compose", "--project-directory", str(ROOT),
            "--env-file", str(env_file), *args, "config",
            "--no-env-resolution", "--format", "json",
        ],
        capture_output=True,
        text=True,
        env=environment,
        check=True,
    )
    return json.loads(result.stdout)


def test_default_compose_keeps_database_only(tmp_path: Path) -> None:
    """The pre-existing database-only invocation must not start the API."""
    config = compose_config(tmp_path)
    assert set(config["services"]) == {"pgvector"}
    assert config["services"]["pgvector"]["ports"][0]["published"] == "5544"


def test_api_uses_internal_db_port_and_persistent_uploads(tmp_path: Path) -> None:
    """External port and host upload directory must not leak into the container."""
    config = compose_config(tmp_path, "--profile", "api")
    api = config["services"]["api"]
    assert api["environment"]["POSTGRES_HOST"] == "pgvector"
    assert api["environment"]["POSTGRES_PORT"] == "5432"
    assert api["environment"]["UPLOAD_DIR"] == "/app/data/uploads"
    assert api["depends_on"]["pgvector"]["condition"] == "service_healthy"
    volume = api["volumes"][0]
    assert volume["source"] == str(ROOT / "custom-uploads")
    assert volume["target"] == "/app/data/uploads"


@pytest.mark.parametrize("migration_status", [0, 1])
def test_startup_migrates_before_server(
    tmp_path: Path, migration_status: int
) -> None:
    """A failed migration prevents startup and an empty AWS profile is removed."""
    alembic = tmp_path / "alembic"
    alembic.write_text(f"#!/bin/sh\nexit {migration_status}\n")
    alembic.chmod(0o755)
    uvicorn = tmp_path / "uvicorn"
    uvicorn.write_text(
        '#!/bin/sh\n[ "${AWS_PROFILE+x}" != x ] || exit 7\n'
        'printf "server started"\n'
    )
    uvicorn.chmod(0o755)
    result = subprocess.run(
        ["/bin/sh", str(ROOT / "docker/start-api.sh")],
        capture_output=True,
        text=True,
        env={"PATH": str(tmp_path), "AWS_PROFILE": ""},
        check=False,
    )
    assert result.returncode == migration_status
    assert ("server started" in result.stdout) == (migration_status == 0)
