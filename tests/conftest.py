"""Test fixtures.

Unit tests need nothing external. Integration/API/privacy/security tests use the
`freight_assistant_test` database and the capstone data folder (SOURCE_DATA_DIR); they
are skipped automatically if either is missing. The full dataset is ingested once per
test session (OCR results are cached, so this takes ~20 s).
"""
from __future__ import annotations

import os
import socket
import threading
import time

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL",
                         "postgresql+psycopg://app_user:devpass@127.0.0.1:5432/freight_assistant_test")
PASSWORD = "TestPassw0rd!2026"


def _db_available() -> bool:
    try:
        import psycopg
        psycopg.connect(TEST_DB.replace("postgresql+psycopg", "postgresql"), connect_timeout=2).close()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def settings():
    from backend.core.config import get_settings

    s = get_settings()
    s.llm_provider = "offline"
    s.login_rate_limit_per_minute = 1000
    s.embedding_provider = "local_lsa"
    return s


@pytest.fixture(scope="session")
def data_available(settings):
    return settings.exports_dir.exists() and settings.company_dir.exists()


@pytest.fixture(scope="session")
def loaded_db(settings, data_available):
    if not data_available or not _db_available():
        pytest.skip("test database or capstone data not available")
    from backend.core import database
    from backend.core.database import SessionLocal, init_db, reset_engine
    from backend.ingestion.pipeline import run_ingestion
    from backend.privacy.vault import reset_vault
    from backend.rag.indexer import build_index
    from backend.services.admin_service import create_user, link_chat
    from backend.ingestion.clean_exports import parse_simple_csv
    from backend.models import User
    from backend.integrations.embedding_client import reset_embedder

    settings.var_dir = settings.var_dir  # OCR cache is shared (encrypted)
    reset_engine(TEST_DB)
    reset_vault()
    reset_embedder()
    init_db(drop=True)
    run_ingestion()
    build_index()
    db = SessionLocal()
    users = {}
    for un, role in (("t_admin", "admin"), ("t_ops1", "operations"), ("t_ops2", "operations"), ("t_sup", "supervisor")):
        users[un] = create_user(db, un, un, f"{un}@selatbestari.example", role, PASSWORD)
    for r in parse_simple_csv(settings.company_dir / "telegram_contacts.csv"):
        link_chat(db, users["t_admin"], r["chat_id"], r["party_id"], r.get("contact_name"))
    db.close()
    yield database
    reset_engine(TEST_DB)


@pytest.fixture()
def db(loaded_db):
    from backend.core.database import SessionLocal

    s = SessionLocal()
    yield s
    s.close()


@pytest.fixture(scope="session")
def client(loaded_db):
    from fastapi.testclient import TestClient

    from backend.main import app

    with TestClient(app) as c:
        yield c


def login(client, username):
    r = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert r.status_code == 200, r.text
    client.cookies.clear()      # tests authenticate explicitly with the bearer token
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture(scope="session")
def tokens(client):
    return {u: login(client, u) for u in ("t_admin", "t_ops1", "t_ops2", "t_sup")}


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


@pytest.fixture(scope="session")
def telegram_sim(settings):
    import uvicorn

    from tests.fakes import telegram_sim as sim

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(sim.app, host="127.0.0.1", port=port, log_level="error"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    time.sleep(1.0)
    settings.telegram_api_base = f"http://127.0.0.1:{port}"
    yield sim
    server.should_exit = True


@pytest.fixture(scope="session")
def smtp_sink(settings):
    from aiosmtpd.controller import Controller

    class Sink:
        def __init__(self):
            self.messages = []

        async def handle_DATA(self, server, session, envelope):
            self.messages.append({"to": envelope.rcpt_tos, "data": envelope.content.decode("utf-8", "replace")})
            return "250 OK"

    h = Sink()
    port = _free_port()
    c = Controller(h, hostname="127.0.0.1", port=port)
    c.start()
    settings.smtp_host, settings.smtp_port = "127.0.0.1", port
    yield h
    c.stop()
