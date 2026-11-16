from tests.test_backend import lab  # noqa: F401


def test_nonempty_directory_is_known_failure_without_child_barrier(lab):
    project = lab.project()
    lab.service.reject['file.remove'] = 'DirectoryNotEmpty'
    op = lab.accept('DELETE', f'/projects/{project}/files?path=folder')
    result = lab.complete(op)
    assert result['status'] == 'Failed' and result['outcome_known']
    assert result['error']['code'] == 'DirectoryNotEmpty'
    assert 'не пуста' in result['error']['message']
    step = lab.db.execute('SELECT outcome_known FROM rpc_steps WHERE operation_id=%s', (op,)).fetchone()
    assert step['outcome_known']
    child = lab.accept('PUT', f'/projects/{project}/files/content?path=folder/a',
                       json={'content': 'YQ==', 'expected_revision': None})
    assert lab.complete(child)['status'] == 'Succeeded'


def test_generic_filesystem_failure_keeps_barrier_and_explains_it(lab):
    project = lab.project()
    lab.service.reject['file.remove'] = 'FilesystemError'
    op = lab.accept('DELETE', f'/projects/{project}/files?path=folder')
    assert lab.complete(op)['status'] == 'RecoveryRequired'
    result = lab.request('PUT', f'/projects/{project}/files/content?path=folder/a',
                         json={'content': 'YQ==', 'expected_revision': None})
    assert result.status_code == 409 and result.json()['code'] == 'FileOutcomeUnknown'
    assert 'проверки результата' in result.json()['message']
