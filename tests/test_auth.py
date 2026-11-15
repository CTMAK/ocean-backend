"""Exercise real login and authorization through HTTP against disposable PostgreSQL schemas."""
import hashlib
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ocean_backend.api import create_app
from ocean_backend.auth import set_password
from ocean_backend.core import Problem, identity
from ocean_backend.worker import Execution
from tests.test_backend import lab  # noqa: F401 -- shared PostgreSQL fixture

PASSWORD = "a unique fixture password 2026!"


def client(lab):
    return TestClient(create_app(lab.settings))


def signin(http, name="alice", password=PASSWORD):
    return http.post("/api/v1/auth/login", json={"username": name, "password": password})


def test_login_logout_and_expiry(lab):
    user_id = set_password(lab.db, "Alice", PASSWORD)
    with client(lab) as http:
        assert http.get("/api/v1/auth/me").status_code == 401
        assert signin(http, password="wrong but long password").status_code == 401
        assert signin(http, name="nobody").status_code == 401
        response = signin(http, name=" ALICE ")
        assert response.status_code == 200
        token = response.json()["access_token"]
        assert response.json()["expires_in"] == 43200
        headers = {"Authorization": "Bearer " + token}
        assert http.get("/api/v1/auth/me", headers=headers).json() == {
            "id": str(user_id), "username": "alice", "admin": False}
        row = lab.db.execute("SELECT token_hash FROM auth_sessions").fetchone()
        assert bytes(row["token_hash"]) == hashlib.sha256(token.encode()).digest()
        assert token.encode() not in bytes(row["token_hash"])
        assert http.post("/api/v1/auth/logout", headers=headers).status_code == 204
        assert http.get("/api/v1/auth/me", headers=headers).status_code == 401
        token = signin(http).json()["access_token"]
        lab.db.execute("UPDATE auth_sessions SET expires_at=clock_timestamp()-interval '1 second'")
        assert http.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + token}).status_code == 401
        # Legacy Clerk-shaped JWTs are never accepted by the new authentication path.
        assert http.get("/api/v1/projects", headers={"Authorization": "Bearer eyJ.legacy.jwt"}).status_code == 401


def test_local_login_can_accept_project_invite(lab):
    project_id = lab.project()
    owner = identity(lab.db, "test", "user_owner")["id"]
    set_password(lab.db, "owner", PASSWORD, existing_user=owner)
    set_password(lab.db, "reader", PASSWORD)
    path = f"/api/v1/projects/{project_id}"
    with client(lab) as http:
        owner_token = signin(http, name="owner").json()["access_token"]
        member_token = signin(http, name="reader").json()["access_token"]
        owner_headers = {"Authorization": f"Bearer {owner_token}", "Idempotency-Key": str(uuid4())}
        member_headers = {"Authorization": f"Bearer {member_token}", "Idempotency-Key": str(uuid4())}
        assert http.get(path, headers=member_headers).status_code == 404
        invitation = http.post(path + "/invites", headers=owner_headers, json={"role": "reader"})
        assert invitation.status_code == 201
        accepted = http.post("/api/v1/project-invites/accept", headers=member_headers,
                             json={"token": invitation.json()["token"]})
        assert accepted.json() == {"project_id": project_id, "role": "reader"}
        assert http.get(path, headers=member_headers).json()["role"] == "reader"
        member = http.get(path + "/members", headers=owner_headers).json()["items"][0]
        assert member["username"] == "reader"
        assert http.delete(path + "/members/" + member["id"], headers=owner_headers).status_code == 204
        assert http.get(path, headers=member_headers).status_code == 404


def test_password_reset_revokes_all_sessions(lab):
    user = set_password(lab.db, "alice", PASSWORD)
    with client(lab) as http:
        first = signin(http).json()["access_token"]
        second = signin(http).json()["access_token"]
        assert first != second
        assert set_password(lab.db, "alice", "replacement fixture password!", replace=True) == user
        for token in (first, second):
            assert http.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + token}).status_code == 401
        assert signin(http).status_code == 401
        assert signin(http, password="replacement fixture password!").status_code == 200


def test_login_rate_limit_is_durable(lab):
    set_password(lab.db, "alice", PASSWORD)
    with client(lab) as http:
        for _ in range(5):
            assert signin(http, password="incorrect fixture password").status_code == 401
        assert signin(http).status_code == 429
        # A new API instance still observes the database-backed limit.
        with client(lab) as restarted:
            assert signin(restarted).status_code == 429
        lab.db.execute("UPDATE login_limits SET window_start=clock_timestamp()-interval '6 minutes'")
        assert signin(http).status_code == 200


def test_local_login_preserves_existing_owner_and_admin(lab):
    project_id = lab.project()
    owner = identity(lab.db, "test", "user_owner")["id"]
    assert set_password(lab.db, "owner", PASSWORD, existing_user=owner, admin=True) == owner
    other = set_password(lab.db, "other", PASSWORD)
    with client(lab) as http:
        token = signin(http, name="owner").json()["access_token"]
        headers = {"Authorization": "Bearer " + token}
        assert http.get(f"/api/v1/projects/{project_id}", headers=headers).status_code == 200
        assert http.get("/api/v1/auth/me", headers=headers).json()["admin"] is True
        assert http.get("/api/v1/admin/diagnostics", headers=headers).status_code == 200
        token = signin(http, name="other").json()["access_token"]
        headers = {"Authorization": "Bearer " + token}
        assert http.get(f"/api/v1/projects/{project_id}", headers=headers).status_code == 404
        assert http.get("/api/v1/admin/diagnostics", headers=headers).status_code == 403
        assert other != owner


def test_authenticated_project_and_file_api(lab):
    set_password(lab.db, "alice", PASSWORD)
    with client(lab) as http:
        token = signin(http).json()["access_token"]
        headers = {"Authorization": "Bearer " + token, "Idempotency-Key": str(uuid4())}
        response = http.post("/api/v1/projects", headers=headers, json={"name": "local-auth", "quota_policy": "test"})
        assert response.status_code == 202
        def complete(response):
            operation = response.json()["operation_id"]
            row = lab.db.execute("SELECT * FROM operations WHERE id=%s", (operation,)).fetchone()
            Execution(lab.db, lab.settings, row, lab.service.factory).process()
            return http.get(response.headers["Location"], headers=headers).json()

        project = complete(response)["result"]["project_id"]
        assert http.get(response.headers["Location"], headers=headers).json()["status"] == "Succeeded"
        route = f"/api/v1/projects/{project}/files/content?path=example.txt"
        headers["Idempotency-Key"] = str(uuid4())
        response = http.put(route, headers=headers, json={"content": "aGVsbG8=", "expected_revision": None})
        assert response.status_code == 202
        assert complete(response)["status"] == "Succeeded"
        assert http.get(route, headers=headers).json()["content"] == "aGVsbG8="
        assert http.get("/api/v1/projects", headers=headers).json()["items"][0]["id"] == project


def test_credential_validation_and_linking(lab):
    for name, password in (("ab", PASSWORD), ("bad/name", PASSWORD), ("alice", "short")):
        with pytest.raises(Problem):
            set_password(lab.db, name, password)
    user = set_password(lab.db, "alice", PASSWORD)
    first = lab.db.execute("SELECT salt,password_hash FROM local_credentials WHERE user_id=%s", (user,)).fetchone()
    set_password(lab.db, "bob", PASSWORD)
    second = lab.db.execute("SELECT salt,password_hash FROM local_credentials WHERE username='bob'").fetchone()
    assert first["salt"] != second["salt"] and first["password_hash"] != second["password_hash"]
    assert PASSWORD.encode() not in bytes(first["password_hash"])
    with pytest.raises(Problem, match="UsernameExists"):
        set_password(lab.db, "ALICE", PASSWORD)
    with pytest.raises(Problem, match="UserAlreadyLinked"):
        set_password(lab.db, "another", PASSWORD, existing_user=user)
    with pytest.raises(Problem, match="NotFound"):
        set_password(lab.db, "new", PASSWORD, replace=True)


def test_cors_preflight(lab):
    with client(lab) as http:
        response = http.options("/api/v1/auth/login", headers={"Origin": "https://app.example",
            "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "Content-Type"})
        assert response.status_code == 200
        assert response.headers["Access-Control-Allow-Origin"] == "https://app.example"
        response = http.options("/api/v1/auth/login", headers={"Origin": "https://untrusted.example",
            "Access-Control-Request-Method": "POST"})
        assert response.status_code == 400
