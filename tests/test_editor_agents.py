import base64
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from ocean_backend.api import create_app
from ocean_backend.auth import set_password
from ocean_backend.chat import add_event, tick
from ocean_backend.core import identity
from tests.test_resource_sharing import shared, grant  # noqa: F401
from tests.test_backend import lab  # noqa: F401


def launch(lab, project, scope="team/docs", user="user_owner", interface="chat", agent="codex"):
    operation = lab.accept("POST", f"/projects/{project}/sessions", user=user,
        json={"path": scope, "agent_type": agent, "interface": interface})
    result = lab.complete(operation)
    assert result["status"] == "Succeeded", result
    return result["result"]["session_id"]


def token(lab, client, subject):
    user = identity(lab.db, "test", subject)["id"]
    password = "editor native agent fixture 2026!"
    set_password(lab.db, subject, password, existing_user=user)
    response = client.post("/api/v1/auth/login", json={"username": subject, "password": password})
    assert response.status_code == 200
    return response.json()["access_token"]


@pytest.mark.parametrize("kind,path", [("project", ""), ("directory", "team/docs")])
def test_editor_continues_shared_chat_and_personal_auth_stays_bound(shared, kind, path):
    lab, project = shared
    grant(lab, project, kind, path, "editor")
    session = launch(lab, project)
    route = f"/sessions/{session}/chat"
    view = lab.request("GET", f"/sessions/{session}", user="user_other")
    assert view.status_code == 200 and view.json()["can_manage_account"] is False
    assert lab.request("GET", f"/sessions/{session}").json()["can_manage_account"] is True
    tick(lab.db, lab.settings, lab.service.factory)
    with lab.db.transaction():
        add_event(lab.db, lab.settings, session, {"kind": "auth", "text": "", "data": {
            "url": "https://auth.example/fixture", "user_code": "fixture-private-code", "pending": True}})
    editor_history = lab.request("GET", route + "/events", user="user_other").json()["items"]
    assert editor_history and all(e["kind"] != "auth" for e in editor_history)
    assert any(e["kind"] == "auth" for e in lab.request("GET", route + "/events").json()["items"])
    turn = str(uuid4())
    assert lab.request("PUT", route + "/messages/" + turn, user="user_other", json={"text": "Continue in shared folder"}).status_code == 202
    assert lab.db.execute("SELECT actor_id FROM chat_turns WHERE id=%s", (turn,)).fetchone()["actor_id"] == identity(lab.db,"test","user_other")["id"]
    tick(lab.db, lab.settings, lab.service.factory)
    tick(lab.db, lab.settings, lab.service.factory)
    history = lab.request("GET", route + "/events", user="user_other").json()["items"]
    assert any(e["kind"] == "message" for e in history)
    assert any(e["kind"] == "user" and e["data"]["actor_id"] == str(identity(lab.db,"test","user_other")["id"]) for e in history)
    assert lab.request("POST", route + "/control", user="user_other", json={
        "id": str(uuid4()), "action": "answer", "request_id": str(uuid4()), "answers": {"choice": ["yes"]}}).status_code == 202
    assert lab.request("POST", route + "/control", user="user_other", json={"id": str(uuid4()), "action": "auth_start"}).status_code == 403


@pytest.mark.parametrize("interface", ["chat", "terminal"])
def test_scoped_editor_cannot_touch_ancestor_sibling_or_prefix_session(shared, interface):
    lab, project = shared
    grant(lab, project, role="editor")
    owner_session = launch(lab, project, scope="team", interface=interface)
    before = len(lab.service.calls)
    assert lab.request("GET", f"/sessions/{owner_session}", user="user_other").status_code == 404
    assert lab.request("GET", f"/projects/{project}/sessions", user="user_other").json()["items"] == []
    assert lab.request("POST", f"/sessions/{owner_session}/stop", user="user_other", json={}).status_code == 404
    if interface == "chat":
        assert lab.request("GET", f"/sessions/{owner_session}/chat/events", user="user_other").status_code == 404
        assert lab.request("PUT", f"/sessions/{owner_session}/chat/messages/{uuid4()}", user="user_other", json={"text": "outside"}).status_code == 404
    for scope in ("", "team", "team/docss", "private"):
        assert lab.request("POST", f"/projects/{project}/sessions", user="user_other", json={
            "path": scope, "agent_type": "codex", "interface": interface}).status_code == 404
    assert len(lab.service.calls) == before


def test_new_editor_session_uses_own_profile_and_resume_keeps_it(shared):
    lab, project = shared
    grant(lab, project, role="editor")
    editor = identity(lab.db, "test", "user_other")["id"]
    lab.request("PUT", "/agent-settings/opencode", json={"content": '{"model":"owner/model"}', "expected_revision": None})
    lab.request("PUT", "/agent-settings/opencode", user="user_other", json={"content": '{"model":"editor/model"}', "expected_revision": None})
    session = launch(lab, project, user="user_other", agent="opencode")
    prepare = next(env["data"] for _, method, env in lab.service.calls if method == "session.prepare")
    assert prepare["terminal_owner_id"] == str(editor) and prepare["agent_config"] == '{"model":"editor/model"}'
    assert lab.request("GET", f"/sessions/{session}", user="user_other").json()["can_manage_account"] is True
    assert lab.request("GET", f"/sessions/{session}").json()["can_manage_account"] is False
    lab.service.chat_events[session].append({"kind": "auth", "text": "", "data": {
        "logged_in": True, "account_model": "openai/fixture-account-model"}})
    tick(lab.db, lab.settings, lab.service.factory)
    assert lab.db.execute("SELECT user_id FROM agent_connections WHERE connected").fetchone()["user_id"] == editor
    assert "owner/model" in lab.request("GET", "/agent-settings/opencode").json()["content"]
    assert "openai/fixture-account-model" in lab.request("GET", "/agent-settings/opencode", user="user_other").json()["content"]
    stop = lab.accept("POST", f"/sessions/{session}/stop", json={})
    assert lab.complete(stop)["status"] == "Succeeded"
    resume = lab.accept("POST", f"/sessions/{session}/resume", json={})
    assert lab.complete(resume)["status"] == "Succeeded"
    preparations = [env["data"] for _, method, env in lab.service.calls if method == "session.prepare"]
    assert preparations[-1]["terminal_owner_id"] == str(editor)
    assert lab.request("GET", f"/sessions/{session}").json()["created_by"] == str(editor)


def test_editor_can_resume_owner_chat_without_changing_owner_profile(shared):
    lab, project = shared
    grant(lab, project, role="editor")
    session = launch(lab, project)
    stop = lab.accept("POST", f"/sessions/{session}/stop", user="user_other", json={})
    assert lab.complete(stop)["status"] == "Succeeded"
    resume = lab.accept("POST", f"/sessions/{session}/resume", user="user_other", json={})
    assert lab.complete(resume)["status"] == "Succeeded"
    preparations = [env["data"] for _, method, env in lab.service.calls if method == "session.prepare"]
    assert preparations[-1]["terminal_owner_id"] == str(identity(lab.db,"test","user_owner")["id"])


def test_mixed_reader_project_and_editor_folder_filters_native_before_pagination(shared):
    lab, project = shared
    grant(lab, project, "project", "", "reader")
    grant(lab, project, role="editor")
    ids = []
    for index, scope in enumerate(("private", "team/docss", "team/docs", "team/docs/sub"), 1):
        identifier = f"00000000-0000-0000-0000-{index:012d}"
        lab.db.execute("""INSERT INTO sessions(id,project_id,worker_id,scope,native_id,status,harness_version)
            VALUES (%s,%s,'worker',%s,%s,'Stopped','chat-v1')""", (identifier, project, scope, identifier))
        ids.append(identifier)
    first = lab.request("GET", f"/projects/{project}/sessions?limit=1", user="user_other").json()
    assert [s["id"] for s in first["items"]] == [ids[2]]
    second = lab.request("GET", f"/projects/{project}/sessions?limit=1&cursor="+first["next_cursor"], user="user_other").json()
    assert [s["id"] for s in second["items"]] == [ids[3]] and second["next_cursor"] is None
    assert lab.request("GET", f"/sessions/{ids[0]}", user="user_other").status_code == 404


@pytest.mark.parametrize("kind,path,role", [("project", "", "reader"), ("file", "team/docs/a.txt", "editor")])
def test_readers_and_individual_file_editors_cannot_use_native_sessions(shared, kind, path, role):
    lab, project = shared
    grant(lab, project, kind, path, role)
    session = launch(lab, project)
    assert lab.request("GET", f"/sessions/{session}", user="user_other").status_code == 404
    assert lab.request("GET", f"/projects/{project}/sessions", user="user_other").json()["items"] == []
    response = lab.request("POST", f"/projects/{project}/sessions", user="user_other", json={
        "path": "team/docs", "agent_type": "codex", "interface": "chat"})
    assert response.status_code in {403, 404}


def test_shared_chat_websocket_rechecks_acl_and_filters_account_events(shared):
    lab, project = shared
    grant(lab, project, role="editor")
    session = launch(lab, project)
    tick(lab.db, lab.settings, lab.service.factory)
    with lab.db.transaction():
        add_event(lab.db, lab.settings, session, {"kind": "auth", "text": "fixture-private", "data": {"user_code": "fixture"}})
    with TestClient(create_app(lab.settings)) as http:
        credential = token(lab, http, "user_other")
        with http.websocket_connect(f"/api/v1/sessions/{session}/chat", headers={"Origin": "https://app.example"}) as ws:
            ws.send_json({"type": "auth", "token": credential})
            assert ws.receive_json()["type"] == "attached"
            while True:
                frame = ws.receive_json()
                if frame["type"] == "event": assert frame["event"]["kind"] != "auth"
                if frame["type"] == "state": break
            member = lab.request("GET", f"/projects/{project}/members").json()["items"][0]
            assert lab.request("DELETE", f"/projects/{project}/members/{member['id']}").status_code == 204
            ws.send_json({"type": "ping"})
            assert ws.receive_json() == {"type": "error", "code": "NotFound"}
    assert lab.request("GET", f"/sessions/{session}").json()["status"] == "Running"


def test_shared_terminal_input_stops_after_role_downgrade(shared):
    lab, project = shared
    grant(lab, project, role="editor")
    session = launch(lab, project, interface="terminal")
    with TestClient(create_app(lab.settings)) as http:
        credential = token(lab, http, "user_other")
        with http.websocket_connect(f"/api/v1/sessions/{session}/terminal", headers={"Origin": "https://app.example"}) as ws:
            ws.send_json({"type": "auth", "token": credential})
            assert ws.receive_json()["type"] == "attached"
            assert ws.receive_json()["type"] == "output"
            key = str(uuid4())
            ws.send_json({"type": "input", "id": key, "content": base64.b64encode(b"fixture input").decode()})
            while ws.receive_json().get("type") != "ack": pass
            member = lab.request("GET", f"/projects/{project}/members").json()["items"][0]
            lab.request("PUT", f"/projects/{project}/members/{member['id']}", json={"role": "reader"})
            writes = len([c for c in lab.service.calls if c[1] == "terminal.input"])
            ws.send_json({"type": "input", "id": str(uuid4()), "content": "eA=="})
            frame = ws.receive_json()
            while frame["type"] == "output": frame = ws.receive_json()
            assert frame == {"type": "error", "code": "NotFound"}
            assert len([c for c in lab.service.calls if c[1] == "terminal.input"]) == writes
    assert lab.request("GET", f"/sessions/{session}").json()["status"] == "Running"
