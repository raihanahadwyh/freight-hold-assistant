"""Authority is enforced on the server: direct requests cannot do what screens hide."""


def test_unauthenticated_requests_are_rejected(client):
    client.cookies.clear()
    for path in ("/api/v1/tickets", "/api/v1/dashboard/summary", "/api/v1/audit", "/api/v1/admin/users"):
        assert client.get(path).status_code == 401
    assert client.post("/api/v1/shipments/investigate", json={"identifier": "IM260001"}).status_code == 401


def test_operations_cannot_use_admin_endpoints(client, tokens):
    h = tokens["t_ops1"]
    assert client.get("/api/v1/admin/users", headers=h).status_code == 403
    assert client.post("/api/v1/admin/users", headers=h, json={"username": "x_x", "full_name": "x", "email": "a@b.co",
                                                               "role": "admin", "password": "Abcdefgh1234"}).status_code == 403
    assert client.post("/api/v1/admin/telegram-links", headers=h,
                       json={"chat_id": "123456", "party_id": "P1001"}).status_code == 403


def test_admin_cannot_see_or_approve_tickets(client, tokens):
    h = tokens["t_admin"]
    assert client.get("/api/v1/tickets", headers=h).status_code == 403
    assert client.post("/api/v1/tickets/1/approve", headers=h, json={"draft_id": 1, "confirm_send": True}).status_code == 403
    assert client.post("/api/v1/shipments/investigate", headers=h, json={"identifier": "IM260001"}).status_code == 403


def test_operations_cannot_reassign(client, tokens):
    assert client.post("/api/v1/tickets/1/reassign", headers=tokens["t_ops1"], json={"user_id": 1}).status_code == 403


def test_denied_attempts_are_audited(client, tokens):
    client.get("/api/v1/admin/users", headers=tokens["t_ops2"])
    ev = client.get("/api/v1/audit", headers=tokens["t_sup"], params={"action": "authorization_denied"}).json()["events"]
    assert any(e["result"] == "denied" for e in ev)


def test_logout_invalidates_session(client):
    from tests.conftest import login

    h = login(client, "t_ops2")
    assert client.get("/api/v1/auth/me", headers=h).status_code == 200
    client.post("/api/v1/auth/logout", headers=h)
    assert client.get("/api/v1/auth/me", headers=h).status_code == 401


def test_wrong_password_and_lockout(client):
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"username": "t_ops2", "password": "wrong-password-1"})
    r = client.post("/api/v1/auth/login", json={"username": "t_ops2", "password": "TestPassw0rd!2026"})
    assert r.status_code == 401 and "locked" in r.json()["detail"]
    from backend.core.database import SessionLocal
    from backend.models import User
    db = SessionLocal()
    u = db.query(User).filter_by(username="t_ops2").one()
    u.locked_until = None
    db.commit()
    db.close()


def test_path_traversal_and_unknown_documents(client, tokens):
    h = tokens["t_ops1"]
    for bad in ("..%2F..%2Fetc%2Fpasswd", "../../.env", "SOP-IMP-04-v3%00"):
        assert client.get(f"/api/v1/documents/{bad}/pages/1", headers=h).status_code in (404, 422)


def test_signed_link_tampering_rejected(client, tokens):
    from backend.rag.citations import page_link

    url = page_link("SOP-IMP-04", 2, "3").split("/api/v1")[1]
    assert client.get("/api/v1" + url).status_code == 200                       # valid signed link
    assert client.get("/api/v1" + url.replace("pages/2", "pages/3")).status_code == 401   # page changed
    assert client.get("/api/v1" + url[:-4] + "0000").status_code == 401         # signature changed


def test_identity_documents_never_served(client, tokens):
    from backend.core.database import SessionLocal
    from backend.models import Document
    db = SessionLocal()
    d = db.query(Document).filter_by(doc_type="ID_CARD").first()
    db.close()
    r = client.get(f"/api/v1/documents/{d.doc_id}/pages/{d.page_start}", headers=tokens["t_sup"])
    assert r.status_code == 403


def test_webhook_requires_secret(client, settings):
    settings.telegram_webhook_secret = "s3cret-test"
    upd = {"update_id": 77, "message": {"chat": {"id": 1}, "text": "hi"}}
    assert client.post("/api/v1/telegram/webhook", json=upd).status_code == 401
    assert client.post("/api/v1/telegram/webhook", json=upd,
                       headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 401


def test_login_rate_limit(client, settings):
    from backend.core.dependencies import limiter
    old = settings.login_rate_limit_per_minute
    settings.login_rate_limit_per_minute = 3
    limiter.hits.clear()
    codes = [client.post("/api/v1/auth/login", json={"username": "nobody", "password": "x"}).status_code for _ in range(5)]
    settings.login_rate_limit_per_minute = old
    limiter.hits.clear()
    assert 429 in codes
