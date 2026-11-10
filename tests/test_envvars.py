import base64

import pytest
from cryptography.exceptions import InvalidTag
from sqlalchemy.orm import Session

from team_bot.crypto import Cipher, load_master_key
from team_bot.db import make_engine
from team_bot.models import EnvVar, Project


def test_cipher_roundtrip_and_context(tmp_path):
    key = load_master_key(None, tmp_path)
    assert (tmp_path / "keyfile").stat().st_mode & 0o777 == 0o600
    assert load_master_key(None, tmp_path) == key
    cipher = Cipher(key)
    blob = cipher.encrypt("s3cret", "env_var")
    assert b"s3cret" not in blob
    assert cipher.decrypt(blob, "env_var") == "s3cret"
    with pytest.raises(InvalidTag):
        cipher.decrypt(blob, "other")


def test_configured_key(tmp_path):
    raw = bytes(range(32))
    assert load_master_key(base64.urlsafe_b64encode(raw).decode(), tmp_path) == raw
    with pytest.raises(ValueError):
        load_master_key(base64.urlsafe_b64encode(b"short").decode(), tmp_path)


def test_create_masks_and_encrypts(client, settings, alice):
    resp = client.post(
        "/api/env-vars", json={"name": "DB_PASSWORD", "value": "hunter2-long"}, headers=alice
    )
    assert resp.status_code == 201
    var = resp.json()
    assert var["sensitive"] is True  # guessed from name
    assert var["masked_value"] == "••••••"
    assert "hunter2" not in resp.text and var["value"] is None

    plain = client.post(
        "/api/env-vars", json={"name": "REGION", "value": "us-east-1a"}, headers=alice
    ).json()
    assert plain["sensitive"] is False and plain["masked_value"] == "••••••1a"
    assert plain["value"] == "us-east-1a"  # non-sensitive values are shown to the owner

    with Session(make_engine(settings.resolved_database_url)) as s:
        stored = s.get(EnvVar, var["id"])
        assert b"hunter2" not in stored.encrypted_value


def test_duplicate_and_invalid_names(client, alice):
    body = {"name": "A", "value": "1"}
    assert client.post("/api/env-vars", json=body, headers=alice).status_code == 201
    assert client.post("/api/env-vars", json=body, headers=alice).status_code == 409
    bad = {"name": "1BAD-NAME", "value": "1"}
    assert client.post("/api/env-vars", json=bad, headers=alice).status_code == 422


def test_update_delete_and_isolation(client, alice, bob):
    var = client.post("/api/env-vars", json={"name": "X", "value": "1"}, headers=alice).json()
    assert client.get("/api/env-vars", headers=bob).json() == []
    assert (
        client.patch(f"/api/env-vars/{var['id']}", json={"value": "2"}, headers=bob).status_code
        == 404
    )
    resp = client.patch(
        f"/api/env-vars/{var['id']}",
        json={"value": "abcdefghij", "sensitive": False, "description": "d"},
        headers=alice,
    )
    assert resp.json()["masked_value"] == "••••••ij"
    hidden = client.patch(f"/api/env-vars/{var['id']}", json={"sensitive": True}, headers=alice)
    assert hidden.json()["value"] is None and "abcdefghij" not in hidden.text
    assert client.delete(f"/api/env-vars/{var['id']}", headers=alice).status_code == 204
    assert client.get("/api/env-vars", headers=alice).json() == []


def test_project_scope_requires_access(client, settings, alice, bob):
    with Session(make_engine(settings.resolved_database_url)) as s:
        p = Project(owner_id=1, name="p", path="/tmp/p")
        s.add(p)
        s.commit()
        pid = p.id
    body = {"name": "K", "value": "v", "project_id": pid}
    assert client.post("/api/env-vars", json=body, headers=bob).status_code == 404
    var = client.post("/api/env-vars", json=body, headers=alice).json()
    assert var["scope"] == "project"
    assert client.get(f"/api/env-vars?project_id={pid}", headers=alice).json()[0]["name"] == "K"
