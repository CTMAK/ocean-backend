import base64
from uuid import uuid4

import pytest

from ocean_backend.core import checksum
from ocean_backend.rpc import Rejected
from tests.test_backend import lab  # noqa: F401


@pytest.fixture
def shared(lab):
    project = lab.project()
    folders = {"", "team", "team/docs", "team/docs/sub", "team/docss", "private", "other"}
    files = {"team/docs/a.txt", "team/docs/sub/b.txt", "team/docss/secret.txt", "private/secret.txt", "other/b.txt"}
    for path in files:
        data = path.encode()
        lab.service.files[project, path] = {"content": base64.b64encode(data).decode(), "revision": checksum(data)}
    original = lab.service.storage

    def storage(method, data):
        path = data.get("path")
        if method == "file.list":
            if path not in folders:
                raise Rejected("NotFound")
            prefix = path + "/" if path else ""
            names = {p[len(prefix):].split('/')[0] for p in folders | files if p.startswith(prefix) and p != path}
            return {"entries": sorted(names)}
        if method == "file.stat" and path in folders:
            return {"type": "directory", "size": 0, "mode": 0o700, "mtime_ns": 1}
        if method in {"file.read", "file.stat"} and (project, path) not in lab.service.files:
            raise Rejected("NotFound")
        return original(method, data)
    lab.service.storage = storage
    return lab, project


def grant(lab, project, kind="directory", path="team/docs", role="reader", user="user_other"):
    response = lab.request("POST", f"/projects/{project}/invites",
        json={"role": role, "target_kind": kind, "path": path})
    assert response.status_code == 201, response.text
    accepted = lab.request("POST", "/project-invites/accept", user=user, json={"token": response.json()["token"]})
    assert accepted.status_code == 200, accepted.text
    return accepted.json()


def test_directory_grant_filters_tree_and_direct_reads(shared):
    lab, project = shared
    accepted = grant(lab, project)
    assert accepted["path"] == "team/docs"
    root = f"/projects/{project}"
    project_view = lab.request("GET", root, user="user_other").json()
    assert project_view["access"] == [{"kind": "directory", "path": "team/docs", "role": "reader"}]
    assert len(lab.request("GET", "/projects?limit=1", user="user_other").json()["items"]) == 1
    for path, entries in (("", ["team"]), ("team", ["docs"]), ("team/docs", ["a.txt", "sub"])):
        assert lab.request("GET", root + "/files", user="user_other", params={"path": path}).json()["entries"] == entries
    assert lab.request("GET", root + "/files/content", user="user_other", params={"path": "team/docs/a.txt"}).status_code == 200
    calls = len(lab.service.calls)
    for path in ("private/secret.txt", "team/docss/secret.txt", "team/docs/../docss/secret.txt"):
        result = lab.request("GET", root + "/files/content", user="user_other", params={"path": path})
        assert result.status_code in {404, 422}
    assert len(lab.service.calls) == calls  # Denied before Storage RPC.
    assert lab.request("PUT", root + "/files/content?path=team/docs/a.txt", user="user_other",
        json={"content": "YQ==", "expected_revision": None}).status_code == 403


def test_file_grant_does_not_reveal_siblings_or_allow_directory_actions(shared):
    lab, project = shared
    grant(lab, project, "file", "team/docs/a.txt", "editor")
    root = f"/projects/{project}"
    assert lab.request("GET", root + "/files?path=team/docs", user="user_other").json()["entries"] == ["a.txt"]
    for path in ("team/docs/sub/b.txt", "team/docs/new.txt"):
        assert lab.request("GET", root + "/files/content", user="user_other", params={"path": path}).status_code == 404
    current = lab.service.files[project, "team/docs/a.txt"]
    op = lab.accept("PUT", root + "/files/content?path=team/docs/a.txt", user="user_other",
        json={"content": "Yg==", "expected_revision": current["revision"]})
    assert lab.complete(op)["status"] == "Succeeded"
    assert lab.request("GET", f"/operations/{op}", user="user_other").status_code == 200
    assert lab.request("DELETE", root + "/files?path=team/docs/a.txt", user="user_other").status_code == 404
    assert lab.request("POST", root + "/directories", user="user_other", json={"path": "team/docs/new"}).status_code == 404


def test_mixed_roles_and_revocation_apply_to_pending_operation_visibility(shared):
    lab, project = shared
    grant(lab, project)
    grant(lab, project, "directory", "other", "editor")
    root = f"/projects/{project}"
    assert lab.request("PUT", root + "/files/content?path=team/docs/a.txt", user="user_other",
        json={"content": "Yg==", "expected_revision": None}).status_code == 403
    op = lab.accept("PUT", root + "/files/content?path=other/new.txt", user="user_other",
        json={"content": "Yg==", "expected_revision": None})
    assert lab.complete(op)["status"] == "Succeeded"
    members = lab.request("GET", root + "/members").json()["items"]
    member = next(m for m in members if m["path"] == "other")
    assert lab.request("DELETE", root + "/members/" + member["id"]).status_code == 204
    assert lab.request("GET", root, user="user_other").status_code == 200
    assert lab.request("GET", f"/operations/{op}", user="user_other").status_code == 404


def test_sharing_root_rename_and_delete_require_explicit_revocation(shared):
    lab, project = shared
    grant(lab, project)
    root = f"/projects/{project}"
    for path in ("team", "team/docs"):
        response = lab.request("POST", root + "/files/rename",
            json={"path": path, "target": "moved", "expected_target_revision": None})
        assert response.status_code == 409 and response.json()["code"] == "SharedResourceLocked"
        assert lab.request("DELETE", root + "/files", params={"path": path}).json()["code"] == "SharedResourceLocked"
    member = lab.request("GET", root + "/members").json()["items"][0]
    assert lab.request("DELETE", root + "/members/" + member["id"]).status_code == 204
    assert lab.request("GET", root, user="user_other").status_code == 404
    assert lab.request("POST", root + "/files/rename",
        json={"path": "team/docs", "target": "moved", "expected_target_revision": None}).status_code == 202


def test_invitation_validation_and_idempotency(shared):
    lab, project = shared
    root = f"/projects/{project}"
    for kind, path in (("directory", ""), ("project", "team"), ("file", "team/docs"),
                       ("directory", "team/docs/a.txt"), ("file", "../private/secret.txt")):
        assert lab.request("POST", root + "/invites",
            json={"role": "reader", "target_kind": kind, "path": path}).status_code == 422
    assert lab.request("POST", root + "/invites", json={"role": "reader", "target_kind": "directory", "path": "missing"}).status_code == 404
    body = {"role": "editor", "target_kind": "file", "path": "team/docs/a.txt"}
    key = str(uuid4())
    first = lab.request("POST", root + "/invites", key=key, json=body)
    assert first.status_code == 201
    assert lab.request("POST", root + "/invites", key=key, json=body).json() == first.json()
    assert lab.request("POST", root + "/invites", key=key, json={**body, "path": "other/b.txt"}).status_code == 409
    token = {"token": first.json()["token"]}
    key = str(uuid4())
    accepted = lab.request("POST", "/project-invites/accept", key=key, user="user_other", json=token)
    assert lab.request("POST", "/project-invites/accept", key=key, user="user_other", json=token).json() == accepted.json()
    assert lab.request("POST", "/project-invites/accept", user="user_third", json=token).status_code == 404


def test_scoped_session_pagination_and_native_editor_access(shared):
    lab, project = shared
    grant(lab, project, role="editor")
    root = f"/projects/{project}"
    ids = []
    for index, (scope, harness) in enumerate((("private", "test-v1"), ("team/docss", "test-v1"),
        ("team/docs", "chat-v1"), ("team/docs/sub", "test-v1"), ("team/docs", "test-v1")), start=1):
        identifier = f"00000000-0000-0000-0000-{index:012d}"
        lab.db.execute("""INSERT INTO sessions (id,project_id,worker_id,scope,native_id,status,harness_version)
            VALUES (%s,%s,'worker',%s,%s,'Stopped',%s)""", (identifier, project, scope, identifier, harness))
        ids.append(identifier)
    response = lab.request("GET", root + "/sessions?limit=1", user="user_other").json()
    assert [s["id"] for s in response["items"]] == [ids[2]]
    response = lab.request("GET", root + "/sessions?limit=1&cursor=" + response["next_cursor"], user="user_other").json()
    assert [s["id"] for s in response["items"]] == [ids[3]]
    response = lab.request("GET", root + "/sessions?limit=1&cursor=" + response["next_cursor"], user="user_other").json()
    assert [s["id"] for s in response["items"]] == [ids[4]] and response["next_cursor"] is None
    for identifier in ids[:2]:
        assert lab.request("GET", "/sessions/" + identifier, user="user_other").status_code == 404
    assert lab.request("POST", root + "/sessions", user="user_other",
        json={"path": "team/docs", "agent_type": "codex", "interface": "chat"}).status_code == 202
    assert lab.request("POST", root + "/sessions", user="user_other", json={"path": "team/docss"}).status_code == 404


def test_literal_prefix_and_member_pagination(shared):
    lab, project = shared
    # A percent sign and underscore are ordinary file name characters, never LIKE patterns.
    user = lab.request("GET", "/auth/me", user="user_other").json()["id"]
    lab.db.execute("INSERT INTO resource_shares (id,project_id,user_id,role,target_kind,path) VALUES (%s,%s,%s,'reader','directory',%s)",
                   (uuid4(), project, user, "a%_"))
    root = f"/projects/{project}"
    assert lab.request("GET", root + "/files/content?path=abc/secret.txt", user="user_other").status_code == 404
    grant(lab, project, user="user_third")
    page = lab.request("GET", root + "/members?limit=1").json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    next_page = lab.request("GET", root + "/members?limit=1&cursor=" + page["next_cursor"]).json()
    assert len(next_page["items"]) == 1 and next_page["next_cursor"] is None


def test_cross_scope_rename_and_role_downgrade(shared):
    lab, project = shared
    grant(lab, project, role="editor")
    root = f"/projects/{project}"
    assert lab.request("POST", root + "/files/rename", user="user_other", json={
        "path": "team/docs/a.txt", "target": "private/stolen.txt", "expected_target_revision": None}).status_code == 404
    members = lab.request("GET", root + "/members").json()["items"]
    assert lab.request("PUT", root + "/members/" + members[0]["id"], json={"role": "reader"}).status_code == 204
    assert lab.request("PUT", root + "/files/content?path=team/docs/a.txt", user="user_other",
        json={"content": "YQ==", "expected_revision": None}).status_code == 403


def test_pending_rename_cannot_acquire_new_path_grant(shared):
    lab, project = shared
    root = f"/projects/{project}"
    key = str(uuid4())
    body = {"path": "team/docs", "target": "moved", "expected_target_revision": None}
    op = lab.accept("POST", root + "/files/rename", key=key, json=body)
    assert lab.request("POST", root + "/invites", json={
        "role": "reader", "target_kind": "directory", "path": "team/docs"}).json()["code"] == "SharedResourceLocked"
    assert lab.accept("POST", root + "/files/rename", key=key, json=body) == op
