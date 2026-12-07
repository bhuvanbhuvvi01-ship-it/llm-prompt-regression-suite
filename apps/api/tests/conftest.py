"""Test setup: a dedicated database (prompts_test), migrated with Alembic, truncated between tests."""

import os

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/prompts_test")

# Must be set before any application module reads settings.
os.environ.update(
    ENVIRONMENT="test",
    DATABASE_URL=TEST_DATABASE_URL,
    JWT_SECRET="test-secret-test-secret-test-secret-123",
    RATE_LIMIT_PER_MINUTE="10000",
    AUTH_RATE_LIMIT_PER_MINUTE="10000",
    RUN_RATE_LIMIT_PER_MINUTE="10000",
    EMBEDDED_WORKER="false",
    SEED_PASSWORD="seed-password-123",
)
for key in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL", "SEED_API_TOKEN"):
    os.environ.pop(key, None)

import asyncio  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

import psycopg  # noqa: E402
import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from alembic import command  # noqa: E402
from promptsuite.api import ratelimit  # noqa: E402
from promptsuite.api.db import get_engine, get_sessionmaker, sqlalchemy_url  # noqa: E402
from promptsuite.api.main import create_app  # noqa: E402
from promptsuite.api.seed import TABLES, import_project  # noqa: E402
from promptsuite.api.services.targets import provider_env  # noqa: E402
from promptsuite.api.worker import RunWorker  # noqa: E402
from promptsuite.project import load_project  # noqa: E402

API_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = API_DIR.parents[1]
EXAMPLE_CONFIG = REPO_ROOT / "examples" / "promptsuite.yaml"
PASSWORD = "Passw0rd!long"


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(API_DIR / "alembic"))
    cfg.set_main_option("sqlalchemy.url", sqlalchemy_url(TEST_DATABASE_URL))
    command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def clean_state() -> Iterator[None]:
    with get_engine().begin() as c:
        c.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    ratelimit.reset()
    provider_env.cache_clear()
    yield


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def register(client: TestClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    client.cookies.clear()
    res = client.post("/api/auth/register", json={"email": email, "name": email.split("@")[0], "password": password})
    assert res.status_code == 201, res.text
    client.cookies.clear()
    login = client.post("/api/auth/login", json={"email": email, "password": password})
    token = login.cookies.get("ps_session")
    client.cookies.clear()
    body = res.json()["user"]
    assert token
    return {"token": token, "id": body["id"], "role": body["role"]}


def auth(token: str) -> dict[str, str]:
    return {"authorization": f"Bearer {token}"}


def promote(client: TestClient, admin_token: str, user_id: str, role: str) -> None:
    res = client.patch(f"/api/users/{user_id}/role", json={"role": role}, headers=auth(admin_token))
    assert res.status_code == 200, res.text


@pytest.fixture
def admin(client: TestClient) -> dict[str, str]:
    return register(client, "admin@example.com")


@pytest.fixture
def project_data(admin: dict[str, str]) -> None:
    """Imports the example project (models, prompts with versions, suites) owned by the admin."""
    from promptsuite.api.models import User

    with get_sessionmaker()() as db:
        owner = db.get(User, admin["id"])
        assert owner is not None
        import_project(db, load_project(EXAMPLE_CONFIG), owner)


def drain() -> None:
    asyncio.run(RunWorker(get_sessionmaker()).drain())


def start_and_finish(client: TestClient, token: str, suite: str, **body: Any) -> dict[str, Any]:
    res = client.post(f"/api/suites/{suite}/runs", json=body, headers=auth(token))
    assert res.status_code == 202, res.text
    drain()
    run = client.get(f"/api/runs/{res.json()['run']['id']}", headers=auth(token)).json()["run"]
    assert run["status"] == "completed", run
    return dict(run)
