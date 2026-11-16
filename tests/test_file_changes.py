from uuid import uuid4

import pytest

from ocean_backend.rpc import Rejected
from tests.test_backend import lab  # noqa: F401
from tests.test_resource_sharing import shared, grant  # noqa: F401


def install_feed(lab, entries, events):
    original = lab.service.storage
    def storage(method, data):
        if method == 'files.manifest':
            return {'cursor': len(events), 'entries': entries}
        if method == 'changes.read':
            page = events[data['after']:data['after']+data['limit']]
            cursor = page[-1]['seq'] if page else data['after']
            return {'cursor': cursor, 'head': len(events), 'changes': page, 'reset': False,
                    'has_more': cursor < len(events)}
        return original(method, data)
    lab.service.storage = storage


def test_manifest_and_feed_scopes_and_cursor(shared):
    lab, project = shared
    grant(lab, project)
    entries = [{'path': p, 'kind': kind, 'size': 1, 'version': 'opaque'} for p, kind in [
        ('team', 'directory'), ('team/docs', 'directory'), ('team/docs/a.txt', 'file'),
        ('team/docss/secret.txt', 'file'), ('private/secret.txt', 'file'), ('.agents/private', 'file')]]
    events = [
        {'seq': 1, 'action': 'write', 'path': 'private/secret.txt', 'source': 'agent'},
        {'seq': 2, 'action': 'write', 'path': 'team/docs/a.txt', 'source': 'agent', 'session_id': str(uuid4())},
        {'seq': 3, 'action': 'rename', 'path': 'team/docs/a.txt', 'target': 'private/hidden.txt'},
        {'seq': 4, 'action': 'rename', 'path': 'private/hidden.txt', 'target': 'team/docs/new.txt'},
        {'seq': 5, 'action': 'remove', 'path': 'team'},
        {'seq': 6, 'action': 'write', 'path': '.agents/private'},
    ]
    install_feed(lab, entries, events)
    base = f'/projects/{project}/files'
    result = lab.request('GET', base+'/manifest', user='user_other').json()
    assert [e['path'] for e in result['entries']] == ['team', 'team/docs', 'team/docs/a.txt']
    result = lab.request('GET', base+'/changes?limit=1', user='user_other').json()
    assert result['changes'] == [] and result['cursor'] == 1 and result['has_more']
    result = lab.request('GET', base+'/changes?after=1', user='user_other').json()
    assert [e['action'] for e in result['changes']] == ['write', 'remove', 'reset', 'reset']
    assert 'private' not in str(result) and 'session_id' not in str(result)
    assert result['cursor'] == 6 and not result['has_more']
    assert lab.request('GET', base+'/changes?after=-1').status_code == 422
    assert lab.request('GET', base+'/changes?limit=1001').status_code == 422
    calls = len(lab.service.calls)
    assert lab.request('GET', base+'/manifest', user='user_third').status_code == 404
    assert len(lab.service.calls) == calls


def test_file_only_grant_and_unsupported_storage(shared):
    lab, project = shared
    grant(lab, project, 'file', 'team/docs/a.txt')
    install_feed(lab, [], [
        {'seq': 1, 'action': 'write', 'path': 'team/docs/sub/b.txt'},
        {'seq': 2, 'action': 'write', 'path': 'team/docs/a.txt'},
    ])
    base = f'/projects/{project}/files'
    result = lab.request('GET', base+'/changes', user='user_other').json()
    assert [e['seq'] for e in result['changes']] == [2]
    lab.service.reject['files.manifest'] = 'NotFound'
    response = lab.request('GET', base+'/manifest')
    assert response.status_code == 503 and response.json()['code'] == 'FileChangesUnavailable'
    lab.service.reject['files.manifest'] = 'ManifestTooLarge'
    assert lab.request('GET', base+'/manifest').status_code == 413


def test_snapshot_owner_only_idempotency_and_unknown_ack(shared):
    lab, project = shared
    grant(lab, project, role='editor')
    original = lab.service.storage
    snapshots = {}
    def storage(method, data):
        if method == 'snapshot.list':
            return {'head': 4, 'snapshots': [{'id': k, 'cursor': 4, 'created_at': 100.0} for k in snapshots]}
        if method == 'snapshot.create':
            return snapshots.setdefault(data['snapshot_id'], {'project': 'safe@p', 'state': 'safe@s'})
        return original(method, data)
    lab.service.storage = storage
    base = f'/projects/{project}/snapshots'
    assert lab.request('GET', base, user='user_other').status_code == 403
    assert lab.request('POST', base, user='user_other').status_code == 403
    key = str(uuid4())
    op = lab.accept('POST', base, key=key)
    assert lab.accept('POST', base, key=key) == op
    lab.service.drop.add('snapshot.create')
    result = lab.complete(op)
    assert result['status'] == 'Succeeded', result
    assert len(snapshots) == 1
    result = lab.request('GET', base).json()
    assert result['snapshots'][0]['id'] in snapshots
    assert 'safe@' not in str(result)


def test_busy_snapshot_is_known_rejection(lab):
    project = lab.project()
    lab.service.reject['snapshot.create'] = 'LockConflict'
    op = lab.accept('POST', f'/projects/{project}/snapshots')
    result = lab.complete(op)
    assert result['status'] == 'Failed' and result['outcome_known']
