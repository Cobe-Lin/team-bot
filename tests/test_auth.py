from datetime import timedelta

import pytest

from team_bot.auth import service
from team_bot.auth.security import TokenService, hash_password, load_secret_key, verify_password
from team_bot.models import EmailVerification

PW = "correct horse"


def register(client, email, name="u", password=PW):
    return client.post(
        "/api/auth/register", json={"email": email, "password": password, "display_name": name}
    )


def login(client, email, password=PW):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def admin_token(client):
    register(client, "admin@x.com", "Admin")
    return login(client, "admin@x.com").json()["access_token"]


def test_first_user_is_verified_admin(client, mailer):
    resp = register(client, "Admin@X.com ", "Admin")
    assert resp.status_code == 201
    body = resp.json()
    assert body["verification_required"] is False
    assert body["user"]["is_admin"] is True
    assert body["user"]["email"] == "admin@x.com"
    assert mailer.sent == []


def test_second_user_must_verify_by_email(client, mailer, admin_token):
    body = register(client, "bob@x.com", "Bob").json()
    assert body["verification_required"] is True
    assert body["user"]["is_admin"] is False
    assert mailer.sent[-1].to == "bob@x.com"
    assert "http://bot.test/verify-email?token=" in mailer.sent[-1].body

    assert login(client, "bob@x.com").status_code == 403
    assert login(client, "bob@x.com").json()["detail"] == "email_not_verified"

    token = mailer.last_token()
    assert client.post("/api/auth/verify", json={"token": token}).json()["is_verified"] is True
    assert client.post("/api/auth/verify", json={"token": token}).status_code == 400
    assert login(client, "bob@x.com").status_code == 200


def test_duplicate_email_rejected(client, admin_token):
    resp = register(client, "ADMIN@x.com")
    assert resp.status_code == 409
    assert resp.json()["detail"] == "email_taken"


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": PW, "display_name": "a"},
        {"email": "a@x.com", "password": "short", "display_name": "a"},
        {"email": "a@x.com", "password": PW, "display_name": "   "},
    ],
)
def test_register_validation(client, payload):
    assert client.post("/api/auth/register", json=payload).status_code == 422


def test_login_wrong_password_and_unknown_user(client, admin_token):
    assert login(client, "admin@x.com", "wrong password").status_code == 401
    resp = login(client, "ghost@x.com")
    assert resp.status_code == 401
    assert resp.json()["detail"] == "invalid_credentials"


def test_me_requires_valid_token(client, admin_token):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers=auth("garbage")).status_code == 401
    assert client.get("/api/auth/me", headers=auth(admin_token)).json()["email"] == "admin@x.com"


def test_refresh_cookie_flow(client, admin_token):
    cookie = client.cookies.get("team_bot_refresh")
    assert cookie
    resp = client.post("/api/auth/refresh")
    assert resp.status_code == 200
    assert client.get("/api/auth/me", headers=auth(resp.json()["access_token"])).status_code == 200

    client.post("/api/auth/logout")
    assert client.cookies.get("team_bot_refresh") is None
    assert client.post("/api/auth/refresh").status_code == 401


def test_refresh_rejects_access_token(client, admin_token):
    client.cookies.clear()
    client.cookies.set("team_bot_refresh", admin_token, path="/api/auth")
    assert client.post("/api/auth/refresh").status_code == 401


def test_logout_all_revokes_tokens(client, admin_token):
    assert client.post("/api/auth/logout-all", headers=auth(admin_token)).status_code == 204
    assert client.get("/api/auth/me", headers=auth(admin_token)).status_code == 401
    assert client.post("/api/auth/refresh").status_code == 401


def test_resend_is_throttled_and_silent_for_unknown(client, mailer, admin_token):
    register(client, "bob@x.com")
    assert len(mailer.sent) == 1
    resp = client.post("/api/auth/resend-verification", json={"email": "bob@x.com"})
    assert resp.status_code == 202
    assert len(mailer.sent) == 1  # within cooldown
    resp = client.post("/api/auth/resend-verification", json={"email": "ghost@x.com"})
    assert resp.status_code == 202


def test_resend_after_cooldown_invalidates_old_token(client, mailer, admin_token, monkeypatch):
    register(client, "bob@x.com")
    old = mailer.last_token()
    monkeypatch.setattr(service, "RESEND_COOLDOWN", timedelta(0))
    client.post("/api/auth/resend-verification", json={"email": "bob@x.com"})
    assert len(mailer.sent) == 2
    assert client.post("/api/auth/verify", json={"token": old}).status_code == 400
    assert client.post("/api/auth/verify", json={"token": mailer.last_token()}).status_code == 200


def test_expired_token_rejected(client, mailer, admin_token):
    register(client, "bob@x.com")
    factory = client.app.state.session_factory
    with factory() as s:
        rec = s.query(EmailVerification).one()
        rec.expires_at = rec.created_at - timedelta(seconds=1)
        s.commit()
    assert client.post("/api/auth/verify", json={"token": mailer.last_token()}).status_code == 400


def test_admin_can_list_and_verify(client, admin_token):
    bob_id = register(client, "bob@x.com").json()["user"]["id"]
    users = client.get("/api/admin/users", headers=auth(admin_token)).json()
    assert [u["email"] for u in users] == ["bob@x.com", "admin@x.com"]

    resp = client.post(f"/api/admin/users/{bob_id}/verify", headers=auth(admin_token))
    assert resp.json()["is_verified"] is True
    bob_token = login(client, "bob@x.com").json()["access_token"]

    assert client.get("/api/admin/users", headers=auth(bob_token)).status_code == 403
    assert client.post("/api/admin/users/999/verify", headers=auth(admin_token)).status_code == 404


def test_password_hashing():
    h = hash_password(PW)
    assert h.startswith("$argon2id$")
    assert verify_password(h, PW)
    assert not verify_password(h, "nope")
    assert not verify_password("not-a-hash", PW)


def test_token_service_rejects_wrong_type_and_expired():
    ts = TokenService("k" * 32, access_ttl=timedelta(minutes=5), refresh_ttl=timedelta(seconds=-1))
    access = ts.issue(7, "access", 3)
    claims = ts.verify(access, "access")
    assert (claims.user_id, claims.version) == (7, 3)
    assert ts.verify(access, "refresh") is None
    assert ts.verify(ts.issue(7, "refresh", 3), "refresh") is None  # expired
    assert TokenService("o" * 32, timedelta(5), timedelta(5)).verify(access, "access") is None


def test_secret_key_persisted(tmp_path):
    key = load_secret_key(None, tmp_path)
    assert load_secret_key(None, tmp_path) == key
    assert (tmp_path / "secret.key").stat().st_mode & 0o777 == 0o600
    assert load_secret_key("configured", tmp_path) == "configured"


def test_admin_creates_and_deletes_users(client, alice, bob):
    body = {"email": "Carol@X.com", "password": "password1", "display_name": "Carol"}
    assert client.post("/api/admin/users", json=body, headers=bob).status_code == 403
    resp = client.post("/api/admin/users", json=body, headers=alice)
    assert resp.status_code == 201, resp.text
    carol = resp.json()
    assert carol["email"] == "carol@x.com" and carol["is_verified"] and not carol["is_admin"]
    assert client.post("/api/admin/users", json=body, headers=alice).status_code == 409
    login = client.post("/api/auth/login", json={"email": "carol@x.com", "password": "password1"})
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    client.post("/api/specs", json={"title": "S", "category": "c", "content": "x"}, headers=headers)

    assert client.delete(f"/api/admin/users/{carol['id']}", headers=bob).status_code == 403
    assert client.delete(f"/api/admin/users/{carol['id']}", headers=alice).status_code == 204
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    emails = [u["email"] for u in client.get("/api/admin/users", headers=alice).json()]
    assert "carol@x.com" not in emails
    assert client.delete(f"/api/admin/users/{carol['id']}", headers=alice).status_code == 404


def test_admin_cannot_delete_self_or_last_admin(client, alice):
    me = client.get("/api/auth/me", headers=alice).json()
    resp = client.delete(f"/api/admin/users/{me['id']}", headers=alice)
    assert resp.status_code == 422 and resp.json()["detail"] == "cannot_delete_self"
    body = {"email": "d@x.com", "password": "password1", "display_name": "D", "is_admin": True}
    d = client.post("/api/admin/users", json=body, headers=alice).json()
    assert d["is_admin"] is True
    assert client.delete(f"/api/admin/users/{d['id']}", headers=alice).status_code == 204
