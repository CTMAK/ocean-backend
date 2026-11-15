"""Public registration against isolated, migrated PostgreSQL schemas."""
import hashlib
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ocean_backend import auth
from ocean_backend.api import create_app
from ocean_backend.config import Settings
from ocean_backend.worker import Execution
from tests.test_auth import PASSWORD, signin
from tests.test_backend import lab  # noqa: F401 -- shared PostgreSQL fixture

ROUTE = "/api/v1/auth/register"


def client(lab, enabled=True):
    return TestClient(create_app(replace(lab.settings, registration_enabled=enabled)))


@pytest.mark.parametrize("flag", [False, True, "absent", "true", 1, None])
def test_registration_configuration(flag, monkeypatch, tmp_path):
    config = json.loads((Path(__file__).resolve().parents[1] / "examples/config.json").read_text())
    if flag == "absent":
        config["auth"].pop("registration_enabled", None)
    else:
        config["auth"]["registration_enabled"] = flag
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config))
    secret = tmp_path / "key"
    secret.write_bytes(b"x" * 32)
    monkeypatch.setenv("OCEAN_CONFIG", str(path))
    monkeypatch.setenv("OCEAN_SECRET_KEY_FILE", str(secret))
    monkeypatch.setenv("OCEAN_DATABASE_URL", "unused")
    if flag == "absent" or type(flag) is bool:
        assert Settings.load().registration_enabled is (flag is True)
    else:
        with pytest.raises(ValueError, match="registration_enabled"):
            Settings.load()


def test_registration_disabled(lab, monkeypatch):
    def no_hash(*args, **kwargs):
        pytest.fail("Disabled registration must not hash passwords")
    monkeypatch.setattr(auth, "derive", no_hash)
    with client(lab, False) as http:
        assert http.get(ROUTE).json() == {"enabled": False}
        response = http.post(ROUTE, json={"username": "alice", "password": PASSWORD})
        assert response.status_code == 403
        assert response.json()["code"] == "RegistrationDisabled"
        assert http.get(ROUTE).headers["Cache-Control"] == "no-store"
    assert lab.db.execute("SELECT count(*) AS n FROM local_credentials").fetchone()["n"] == 0


def test_registration_login_and_project_files(lab):
    with client(lab) as http:
        assert http.get(ROUTE).json() == {"enabled": True}
        created = http.post(ROUTE, json={"username": " ALIce ", "password": PASSWORD})
        assert created.status_code == 201
        account = created.json()
        assert account["username"] == "alice" and account["admin"] is False
        assert set(account) == {"id", "username", "admin"}
        assert lab.db.execute("SELECT count(*) AS n FROM auth_sessions").fetchone()["n"] == 0
        credential = lab.db.execute("SELECT salt,password_hash FROM local_credentials").fetchone()
        assert bytes(credential["password_hash"]) == auth.derive(PASSWORD.encode(), bytes(credential["salt"]))
        token = signin(http).json()["access_token"]
        headers = {"Authorization": "Bearer " + token, "Idempotency-Key": str(uuid4())}
        assert http.get("/api/v1/auth/me", headers=headers).json() == account
        assert http.get("/api/v1/admin/diagnostics", headers=headers).status_code == 403
        assert http.get("/api/v1/projects", headers=headers).json()["items"] == []

        def complete(response):
            assert response.status_code == 202
            operation = lab.db.execute("SELECT * FROM operations WHERE id=%s",
                                       (response.json()["operation_id"],)).fetchone()
            Execution(lab.db, lab.settings, operation, lab.service.factory).process()
            result = http.get(response.headers["Location"], headers=headers).json()
            assert result["status"] == "Succeeded", result
            return result["result"]

        project = complete(http.post("/api/v1/projects", headers=headers,
            json={"name": "new account", "quota_policy": "test"}))["project_id"]
        headers["Idempotency-Key"] = str(uuid4())
        path = f"/api/v1/projects/{project}/files/content?path=hello.txt"
        complete(http.put(path, headers=headers, json={"content": "aGVsbG8=", "expected_revision": None}))
        assert http.get(path, headers=headers).json()["content"] == "aGVsbG8="
        assert http.post("/api/v1/auth/logout", headers=headers).status_code == 204
        assert http.get(path, headers=headers).status_code == 401
        headers["Authorization"] = "Bearer " + signin(http).json()["access_token"]
        assert http.get(path, headers=headers).json()["content"] == "aGVsbG8="


@pytest.mark.parametrize("payload", [
    {"username": "ab", "password": PASSWORD},
    {"username": "bad/name", "password": PASSWORD},
    {"username": "alice", "password": "short"},
    {"username": "alice", "password": "я" * 513},
    {"username": "alice", "password": PASSWORD, "admin": True},
    {"username": "alice", "password": PASSWORD, "existing_user": str(uuid4())},
    {"username": "alice", "password": PASSWORD, "replace": True},
])
def test_registration_invalid_input_cannot_create_accounts(lab, monkeypatch, payload):
    monkeypatch.setattr(auth, "derive", lambda *a, **k: pytest.fail("Invalid input reached scrypt"))
    with client(lab) as http:
        response = http.post(ROUTE, json=payload)
        assert response.status_code == 422
        assert payload["password"] not in response.text
    assert lab.db.execute("SELECT count(*) AS n FROM local_credentials").fetchone()["n"] == 0


def test_registration_duplicate_keeps_existing_password_and_sessions(lab):
    user = auth.set_password(lab.db, "alice", PASSWORD, admin=True)
    with client(lab) as http:
        token = signin(http).json()["access_token"]
        response = http.post(ROUTE, json={"username": " ALICE ", "password": "different secure password"})
        assert response.status_code == 409 and response.json()["code"] == "UsernameExists"
        headers = {"Authorization": "Bearer " + token}
        assert http.get("/api/v1/auth/me", headers=headers).json() == {
            "id": str(user), "username": "alice", "admin": True}
        assert signin(http).status_code == 200
        assert signin(http, password="different secure password").status_code == 401


def test_registration_concurrent_duplicate(lab):
    barrier = threading.Barrier(2)
    with client(lab) as http:
        def attempt(_):
            barrier.wait(timeout=10)
            return http.post(ROUTE, json={"username": "ALICE", "password": PASSWORD})
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, range(2)))
        assert sorted(r.status_code for r in results) == [201, 409]
    assert lab.db.execute("SELECT count(*) AS n FROM local_credentials").fetchone()["n"] == 1
    assert lab.db.execute("SELECT count(*) AS n FROM users WHERE issuer='local'").fetchone()["n"] == 1


def test_registration_rate_limit_survives_restart_and_expires(lab, monkeypatch):
    hashes = []
    def cheap_hash(password, salt):
        hashes.append(True)
        return hashlib.sha256(password + salt).digest()
    monkeypatch.setattr(auth, "derive", cheap_hash)
    with client(lab) as http:
        for i in range(10):
            assert http.post(ROUTE, json={"username": f"member{i}", "password": PASSWORD}).status_code == 201
        for attempt in range(2):
            with client(lab) as restarted:
                response = restarted.post(ROUTE, json={"username": "another", "password": PASSWORD})
                assert response.status_code == 429
                assert response.json()["code"] == "TooManyRegistrationAttempts"
        assert len(hashes) == 10
        lab.db.execute("UPDATE login_limits SET window_start=clock_timestamp()-interval '61 minutes'")
        assert http.post(ROUTE, json={"username": "another", "password": PASSWORD}).status_code == 201
        assert len(hashes) == 11


def test_registration_duplicate_attempts_count_toward_username_limit(lab, monkeypatch):
    auth.set_password(lab.db, "alice", PASSWORD)
    monkeypatch.setattr(auth, "derive", lambda *a, **k: pytest.fail("Duplicate or throttled attempt reached scrypt"))
    with client(lab) as http:
        for _ in range(3):
            assert http.post(ROUTE, json={"username": " ALICE ", "password": PASSWORD}).status_code == 409
        response = http.post(ROUTE, json={"username": "alice", "password": PASSWORD})
        assert response.status_code == 429
        # Registration does not consume the separate login throttle budget.
        assert lab.db.execute("SELECT count(*) AS n FROM login_limits WHERE attempts=3").fetchone()["n"] == 2
