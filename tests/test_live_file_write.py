import base64
from copy import deepcopy

import pytest

from ocean_backend.rpc import Rejected
from tests.test_backend import lab  # noqa: F401
from tests.test_terminal import launch


def enable_writer(lab, project, session):
    lab.db.execute("UPDATE workers SET capabilities=capabilities||'{\"workspace_write\":\"cas-v1\"}'::jsonb")
    original = lab.service.node
    def node(method, envelope):
        if method != 'workspace.write':
            return original(method, envelope)
        step = envelope['operation_id']
        if step in lab.service.node_operations:
            return lab.service.node_operations[step][1]
        assert envelope['session_id'] == session
        current = lab.db.execute('SELECT grant_id,epoch FROM sessions WHERE id=%s', (session,)).fetchone()
        assert envelope['grant_id'] == current['grant_id'] and envelope['epoch'] == current['epoch']
        data = envelope['data']
        result = lab.service.storage('file.write', {**data, 'project_id': project, 'path': 'notes/'+data['path']})
        lab.service.node_operations[step] = (deepcopy(envelope), result)
        return result
    lab.service.node = node


@pytest.mark.parametrize('interface', ['terminal', 'chat'])
def test_live_write_uses_same_grant_and_relative_path(lab, interface):
    project = lab.project()
    op = lab.accept('POST', f'/projects/{project}/sessions', json={'path': 'notes', 'agent_type': 'codex', 'interface': interface})
    session = lab.complete(op)['result']['session_id']
    enable_writer(lab, project, session)
    body = {'content': base64.b64encode(b'edit while running').decode(), 'expected_revision': None}
    operation = lab.accept('PUT', f'/projects/{project}/files/content?path=notes/a.txt', key='live-write', json=body)
    assert lab.complete(operation)['status'] == 'Succeeded'
    assert lab.accept('PUT', f'/projects/{project}/files/content?path=notes/a.txt', key='live-write', json=body) == operation
    env = next(v[2] for v in lab.service.calls if v[1] == 'workspace.write')
    assert env['data']['path'] == 'a.txt'
    assert lab.request('GET', f'/sessions/{session}').json()['status'] == 'Running'
    assert lab.request('POST', f'/projects/{project}/directories', json={'path': 'notes/new'}).json()['code'] == 'DirectoryLocked'


def test_old_worker_does_not_bypass_storage_lock(lab):
    project = lab.project()
    launch(lab, project, path='notes')
    response = lab.request('PUT', f'/projects/{project}/files/content?path=notes/a.txt', json={'content': '', 'expected_revision': None})
    assert response.status_code == 409 and response.json()['code'] == 'DirectoryLocked'
    assert not any(v[1] == 'workspace.write' for v in lab.service.calls)


def test_live_cas_conflict_preserves_agent_content_and_running_state(lab):
    project = lab.project()
    session = launch(lab, project, path='notes')
    enable_writer(lab, project, session)
    lab.service.storage('file.write', {'project_id': project, 'path': 'notes/a.txt', 'content': 'YWdlbnQ=', 'expected_revision': None})
    operation = lab.accept('PUT', f'/projects/{project}/files/content?path=notes/a.txt', json={'content': 'YnJvd3Nlcg==', 'expected_revision': None})
    result = lab.complete(operation)
    assert result['status'] == 'Failed' and result['error']['code'] == 'RevisionConflict'
    assert lab.service.files[project, 'notes/a.txt']['content'] == 'YWdlbnQ='
    assert lab.request('GET', f'/sessions/{session}').json()['status'] == 'Running'


def test_lost_node_ack_reuses_durable_rpc_id(lab):
    project = lab.project()
    session = launch(lab, project, path='notes')
    enable_writer(lab, project, session)
    lab.service.drop.add('workspace.write')
    operation = lab.accept('PUT', f'/projects/{project}/files/content?path=notes/a.txt', json={'content': 'YQ==', 'expected_revision': None})
    assert lab.complete(operation)['status'] == 'Succeeded'
    calls = [v[2] for v in lab.service.calls if v[1] == 'workspace.write']
    assert len(calls) == 2 and calls[0] == calls[1]


def test_writer_binding_change_and_unknown_write_keep_barrier(lab):
    project = lab.project()
    session = launch(lab, project, path='notes')
    enable_writer(lab, project, session)
    operation = lab.accept('PUT', f'/projects/{project}/files/content?path=notes/a.txt', json={'content': '', 'expected_revision': None})
    lab.service.reject['workspace.write'] = 'WorkspaceWriteUnconfirmed'
    assert lab.complete(operation)['status'] == 'RecoveryRequired'
    assert lab.db.execute('SELECT 1 FROM directory_locks WHERE session_id=%s', (session,)).fetchone()
    assert lab.request('GET', f'/sessions/{session}').json()['status'] == 'RecoveryRequired'


@pytest.mark.parametrize("advertised", ["cas-v1", None, "cas-v2", True, {"version": "cas-v1"}])
def test_worker_inventory_discovers_live_writer_and_revokes_stale_support(lab, advertised):
    from ocean_backend.reconciliation import worker_observation

    original = lab.service.node
    def node(method, envelope):
        result = original(method, envelope)
        if method == '/v1/inventory' and advertised is not None:
            result['capabilities']['workspace_write'] = advertised
        return result
    lab.service.node = node
    # A stale cached capability must disappear when the worker no longer advertises it.
    lab.db.execute("UPDATE workers SET capabilities=capabilities||'{\"workspace_write\":\"cas-v1\"}'::jsonb")
    worker_observation(lab.db, lab.settings, lab.service.factory)
    worker = lab.db.execute('SELECT ready,capabilities FROM workers').fetchone()
    assert worker['ready'] is True
    assert worker['capabilities'].get('workspace_write') == ('cas-v1' if advertised == 'cas-v1' else None)
