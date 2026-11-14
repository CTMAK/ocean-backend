"""Backend session catalogue and authenticated WebSocket tests; Node is a fixture."""
import base64
import json
import time
from ocean_backend.worker import schedule_renewal
from uuid import uuid4

from fastapi.testclient import TestClient

from ocean_backend.api import create_app
from ocean_backend.auth import set_password
from ocean_backend.core import identity
from tests.test_backend import lab  # noqa: F401

PASSWORD = 'terminal fixture password 2026!'


def setup(lab):
    project = lab.project()
    user = identity(lab.db, 'test', 'user_owner')['id']
    set_password(lab.db, 'owner', PASSWORD, existing_user=user)
    set_password(lab.db, 'other', PASSWORD)
    http = TestClient(create_app(lab.settings))
    response = http.post('/api/v1/auth/login', json={'username': 'owner', 'password': PASSWORD})
    token = response.json()['access_token']
    return project, http, token


def launch(lab, project, title='Исправить авторизацию', path='backend'):
    op = lab.accept('POST', f'/projects/{project}/sessions', json={'path': path, 'title': title, 'agent_type': 'codex'})
    result = lab.complete(op)
    assert result['status'] == 'Succeeded'
    return result['result']['session_id']


def test_project_session_catalogue_and_terminal_stop(lab):
    project, http, token = setup(lab)
    with http:
        session = launch(lab, project)
        headers = {'Authorization': 'Bearer '+token}
        data = http.get(f'/api/v1/projects/{project}/sessions', headers=headers).json()['items']
        assert len(data) == 1
        row = data[0]
        assert row['id'] == session and row['project_id'] == project
        assert row['title'] == 'Исправить авторизацию' and row['scope'] == 'backend'
        assert row['agent_type'] == 'codex' and row['harness_version'] == 'terminal-v1'
        assert row['created_at'] and row['last_attached_at'] is None
        assert row['phase'] == 'agent'
        assert lab.request('POST', f'/sessions/{session}/turns', json={'text': 'test'}).status_code == 409
        assert lab.request('POST', f'/sessions/{session}/save').status_code == 409
        lab.service.drop.add('session.terminal_stop')
        stop = lab.accept('POST', f'/sessions/{session}/stop')
        assert lab.step(stop)['status'] == 'Running'
        lab.db.execute('UPDATE sessions SET deadline=%s WHERE id=%s', (time.time()+100, session))
        schedule_renewal(lab.db, lab.settings)
        assert lab.db.execute("SELECT count(*) AS n FROM operations WHERE session_id=%s AND kind='session.renew'", (session,)).fetchone()['n'] == 0
        assert lab.db.execute('SELECT count(*) AS n FROM reservations').fetchone()['n'] == 1
        assert lab.complete(stop)['status'] == 'Succeeded'
        row = http.get(f'/api/v1/sessions/{session}', headers=headers).json()
        assert row['status'] == 'Stopped' and row['stopped_at'] and row['fenced']
        assert lab.db.execute('SELECT count(*) AS n FROM directory_locks').fetchone()['n'] == 0
        assert lab.db.execute('SELECT count(*) AS n FROM reservations').fetchone()['n'] == 0


def test_websocket_detach_and_reconnect_same_session(lab):
    project, http, token = setup(lab)
    with http:
        session = launch(lab, project)
        route = f'/api/v1/sessions/{session}/terminal'
        with http.websocket_connect(route) as ws:
            ws.send_json({'type': 'auth', 'token': token})
            assert ws.receive_json()['type'] == 'attached'
            assert ws.receive_json()['type'] == 'output'
            op = str(uuid4())
            ws.send_json({'type': 'input', 'id': op, 'content': base64.b64encode(b'hello\n').decode()})
            while True:
                result = ws.receive_json()
                if result['type'] == 'ack':
                    assert result['id'] == op
                    break
        assert len(lab.service.containers) == 1
        row = lab.db.execute('SELECT * FROM sessions WHERE id=%s', (session,)).fetchone()
        assert row['status'] == 'Running' and row['last_attached_at'] is not None
        assert lab.db.execute('SELECT count(*) AS n FROM reservations').fetchone()['n'] == 1
        with http.websocket_connect(route) as ws:
            ws.send_json({'type': 'auth', 'token': token, 'offset': 0})
            assert ws.receive_json()['session_id'] == session
            output = ws.receive_json()
            assert b'hello' in base64.b64decode(output['output'])
        assert len(lab.service.containers) == 1
        assert not any(method in {'session.terminal_stop', 'grant.revoke'} for _, method, _ in lab.service.calls)


def test_websocket_ownership_origin_and_invalid_token(lab):
    project, http, token = setup(lab)
    with http:
        session = launch(lab, project)
        route = f'/api/v1/sessions/{session}/terminal'
        other = http.post('/api/v1/auth/login', json={'username': 'other', 'password': PASSWORD}).json()['access_token']
        for supplied, expected in [('invalid', 'Unauthenticated'), (other, 'NotFound')]:
            with http.websocket_connect(route) as ws:
                ws.send_json({'type': 'auth', 'token': supplied})
                assert ws.receive_json() == {'type': 'error', 'code': expected}
        from starlette.websockets import WebSocketDisconnect
        try:
            with http.websocket_connect(route, headers={'Origin': 'https://untrusted.example'}):
                raise AssertionError('Untrusted origin accepted')
        except WebSocketDisconnect as error:
            assert error.code == 1008


def test_terminal_session_title_and_path_validation(lab):
    project = lab.project()
    for body in [{'path': '../escape', 'agent_type': 'codex'},
                 {'path': '', 'title': '   ', 'agent_type': 'codex'},
                 {'path': '', 'title': 'bad\nname', 'agent_type': 'claude'},
                 {'path': '', 'agent_type': 'arbitrary-image'}]:
        assert lab.request('POST', f'/projects/{project}/sessions', json=body).status_code == 422
