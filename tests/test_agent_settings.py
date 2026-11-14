"""Native files are private; launches snapshot config once into encrypted input."""
from uuid import uuid4

import pytest

from ocean_backend import agent_settings
from ocean_backend.core import identity
from tests.test_backend import lab  # noqa: F401


@pytest.mark.parametrize('agent,content', [
    ('codex', 'model = "fixture-model"\n'), ('claude', '{"model":"fixture-model"}\n'),
    ('opencode', '{"model":"fixture/model"}\n')])
def test_settings_native_file_and_user_isolation(lab, agent, content):
    url='/agent-settings/'+agent
    assert lab.request('GET', url).json()['revision'] is None
    saved=lab.request('PUT', url, json={'content':content,'expected_revision':None})
    assert saved.status_code==200
    revision=saved.json()['revision']
    owner=identity(lab.db,'test','user_owner')['id']
    path=agent_settings.location(lab.settings,owner,agent)
    assert path.read_text()==content and path.stat().st_mode & 0o777==0o600
    assert lab.request('GET',url,user='user_other').json()['configured'] is False
    assert lab.request('GET','/agent-settings').json()['items'][0].get('content') is None
    assert lab.request('PUT',url,json={'content':content,'expected_revision':None}).status_code==200
    assert lab.request('PUT',url,json={'content':content+'\n','expected_revision':None}).status_code==409
    assert lab.request('PUT',url,json={'content':content+'\n','expected_revision':revision}).status_code==200


@pytest.mark.parametrize('agent,content', [('codex','model = ['),('claude','[]'),('opencode','{"key":NaN}'),
                                         ('opencode','{}\x00'),('claude','{"secret":"'+'x'*65536+'"}')])
def test_bad_config_does_not_replace_saved_file(lab,agent,content):
    url='/agent-settings/'+agent
    response=lab.request('PUT',url,json={'content':content,'expected_revision':None})
    assert response.status_code==422
    assert lab.request('GET',url).json()['configured'] is False
    assert content not in response.text


def test_launch_snapshots_settings_and_retries_keep_original(lab):
    project=lab.project()
    content='model = "first"\n[model_providers.fixture]\nhttp_headers = { Authorization = "fixture-secret" }\n'
    config=lab.request('PUT','/agent-settings/codex',json={'content':content,'expected_revision':None}).json()
    body={'path':'','agent_type':'codex'};key=str(uuid4())
    operation=lab.accept('POST',f'/projects/{project}/sessions',key=key,json=body)
    lab.request('PUT','/agent-settings/codex',json={'content':'model = "second"\n','expected_revision':config['revision']})
    assert lab.accept('POST',f'/projects/{project}/sessions',key=key,json=body)==operation
    record=lab.db.execute('SELECT * FROM operations WHERE id=%s',(operation,)).fetchone()
    snapshot=lab.settings.secrets.decrypt(record['id'],record['input_secret'])
    assert snapshot['agent_config']==content and snapshot['terminal_owner_id']
    assert b'fixture-secret' not in bytes(record['input_secret'])
    assert lab.complete(operation)['status']=='Succeeded'
    prepare=next(envelope['data'] for _,method,envelope in lab.service.calls if method=='session.prepare')
    assert prepare['agent_config']==content and prepare['terminal_owner_id']==snapshot['terminal_owner_id']
    public=lab.request('GET',f'/sessions/{record["session_id"]}').text
    assert 'fixture-secret' not in public and content not in public
