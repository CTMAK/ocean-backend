import base64
from uuid import uuid4

from ocean_backend.chat import tick
from tests.test_backend import lab  # noqa: F401
from tests.test_terminal import setup


def launch(lab,project,path='notes'):
    operation=lab.accept('POST',f'/projects/{project}/sessions',json={'path':path,'agent_type':'codex','interface':'chat'})
    result=lab.complete(operation)
    assert result['status']=='Succeeded',result
    return result['result']['session_id']


def test_durable_stream_and_message_idempotency(lab):
    project=lab.project();session=launch(lab,project)
    id=str(uuid4());url=f'/sessions/{session}/chat/messages/{id}'
    payload={'text':'Проверочный вопрос','attachments':[]}
    assert lab.request('PUT',url,json=payload).status_code==202
    assert lab.request('PUT',url,json=payload).status_code==202
    assert lab.request('PUT',url,json={'text':'другой'}).status_code==409
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'параллельный'}).status_code==409
    tick(lab.db,lab.settings,lab.service.factory)
    tick(lab.db,lab.settings,lab.service.factory)
    events=lab.request('GET',f'/sessions/{session}/chat/events').json()['items']
    assert [e['kind'] for e in events]==['user','ready','turn_started','delta','message','turn_completed']
    assert len({e['sequence'] for e in events})==len(events)
    assert lab.request('PUT',url,json=payload).json()['status']=='Completed'
    assert len([v for v in lab.service.calls if v[1]=='chat.send'])==1
    stored=lab.db.execute('SELECT event_secret FROM chat_events WHERE session_id=%s',(session,)).fetchall()
    assert all('Проверочный'.encode() not in bytes(v['event_secret']) for v in stored)
    assert lab.request('GET',f'/sessions/{session}/chat/events',user='user_other').status_code==404
    listing=lab.request('GET',f'/projects/{project}/sessions?path=notes').json()['items']
    assert len(listing)==1 and listing[0]['title']=='Проверочный вопрос'
    assert lab.request('GET',f'/projects/{project}/sessions?path=other').json()['items']==[]


def test_lost_send_ack_is_not_replayed(lab):
    project=lab.project();session=launch(lab,project)
    lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'Один запрос'})
    lab.service.drop.add('chat.send')
    tick(lab.db,lab.settings,lab.service.factory)
    state=lab.db.execute('SELECT status FROM chat_turns WHERE session_id=%s',(session,)).fetchone()['status']
    assert state=='OutcomeUnknown'
    tick(lab.db,lab.settings,lab.service.factory)
    assert lab.db.execute('SELECT status FROM chat_turns WHERE session_id=%s',(session,)).fetchone()['status']=='Completed'
    assert len([v for v in lab.service.calls if v[1]=='chat.send'])==1


def test_attachments_are_owned_and_forwarded_to_native(lab):
    project=lab.project();session=launch(lab,project)
    id=str(uuid4());url=f'/sessions/{session}/chat/attachments/{id}'
    image=base64.b64encode(b'\x89PNG\r\n\x1a\nfixture-image').decode()
    body={'filename':'image.png','media_type':'image/png','content':image}
    response=lab.request('PUT',url,json=body);assert response.status_code==200,response.text
    assert lab.request('PUT',url,json=body).status_code==200
    assert lab.request('GET',url).content==base64.b64decode(image)
    assert lab.request('GET',url,user='user_other').status_code==404
    assert lab.request('PUT',url,json={**body,'filename':'changed.png'}).status_code==409
    assert lab.request('PUT',f'/sessions/{session}/chat/attachments/{uuid4()}',json={**body,'filename':'../outside'}).status_code==422
    assert lab.request('PUT',f'/sessions/{session}/chat/attachments/{uuid4()}',json={**body,'content':'aW52YWxpZA=='}).status_code==422
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'Что на картинке?','attachments':[id]}).status_code==202
    tick(lab.db,lab.settings,lab.service.factory)
    upload=next(v[2]['data'] for v in lab.service.calls if v[1]=='chat.upload')
    assert upload['content']==image
    send=next(v[2]['data'] for v in lab.service.calls if v[1]=='chat.send')
    assert send['attachments']==[{'id':id,'filename':'image.png','media_type':'image/png'}]


def test_cancel_queued_turn_and_preserve_history_after_stop(lab):
    project=lab.project();session=launch(lab,project)
    message=str(uuid4());lab.request('PUT',f'/sessions/{session}/chat/messages/{message}',json={'text':'Остановить до доставки'})
    response=lab.request('POST',f'/sessions/{session}/chat/control',json={'id':str(uuid4()),'action':'cancel','turn_id':message})
    assert response.status_code==202,response.text
    tick(lab.db,lab.settings,lab.service.factory)
    assert not any(v[1]=='chat.send' for v in lab.service.calls)
    operation=lab.accept('POST',f'/sessions/{session}/stop');assert lab.complete(operation)['status']=='Succeeded'
    tick(lab.db,lab.settings,lab.service.factory)
    assert lab.request('GET',f'/sessions/{session}/chat/events').status_code==200
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'после остановки'}).status_code==409


def test_websocket_history_reconnect_and_origin(lab):
    project,http,token=setup(lab);session=launch(lab,project)
    lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'Сохранить историю'})
    tick(lab.db,lab.settings,lab.service.factory);tick(lab.db,lab.settings,lab.service.factory)
    route=f'/api/v1/sessions/{session}/chat'
    for _ in range(2):
        with http.websocket_connect(route) as ws:
            ws.send_json({'type':'auth','token':token,'after':0})
            assert ws.receive_json()['type']=='attached'
            assert ws.receive_json()['event']['kind']=='user'
    assert len(lab.service.containers)==1
    with http.websocket_connect(route) as ws:
        ws.send_json({'type':'auth','token':'invalid','after':0})
        assert ws.receive_json()['code']=='Unauthenticated'
    from starlette.websockets import WebSocketDisconnect
    try:
        with http.websocket_connect(route,headers={'Origin':'https://outside.example'}):
            raise AssertionError('Wrong origin accepted')
    except WebSocketDisconnect as error:
        assert error.code==1008


def test_model_choice_is_encrypted_idempotent_and_bound_to_message(lab):
    project=lab.project();session=launch(lab,project);id=uuid4()
    url=f'/sessions/{session}/chat/messages/{id}'
    body={'text':'Другой моделью','model':'fixture/model-two'}
    assert lab.request('PUT',url,json=body).status_code==202
    assert lab.request('PUT',url,json=body).status_code==202
    assert lab.request('PUT',url,json={**body,'model':'fixture/model-three'}).status_code==409
    tick(lab.db,lab.settings,lab.service.factory)
    sent=next(v[2]['data'] for v in lab.service.calls if v[1]=='chat.send')
    assert sent['model']=='fixture/model-two'
    events=lab.request('GET',f'/sessions/{session}/chat/events').json()['items']
    assert events[0]['data']['model']=='fixture/model-two'
    stored=lab.db.execute('SELECT body_secret FROM chat_turns WHERE session_id=%s',(session,)).fetchone()
    assert b'fixture/model-two' not in bytes(stored['body_secret'])
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'test','model':'bad\nmodel'}).status_code==422
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',content=b'{"text":"test","model":"bad\\ud800model"}').status_code==422


def test_chat_resume_keeps_uuid_history_and_requires_stopped_fenced_session(lab):
    project=lab.project();session=launch(lab,project)
    lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'Сохранённый диалог'})
    tick(lab.db,lab.settings,lab.service.factory);tick(lab.db,lab.settings,lab.service.factory)
    assert lab.request('POST',f'/sessions/{session}/resume',key=str(uuid4())).status_code==409
    assert lab.complete(lab.accept('POST',f'/sessions/{session}/stop'))['status']=='Succeeded'
    before=lab.request('GET',f'/sessions/{session}/chat/events').json()['items']
    operation=lab.accept('POST',f'/sessions/{session}/resume')
    result=lab.complete(operation);assert result['status']=='Succeeded',result
    row=lab.request('GET',f'/sessions/{session}').json()
    assert row['id']==session and row['epoch']==2 and row['status']=='Running'
    assert lab.request('GET',f'/sessions/{session}/chat/events').json()['items']==before
    prepare=[v[2]['data'] for v in lab.service.calls if v[1]=='session.prepare'][-1]
    assert prepare['from_epoch']==1 and not prepare['restore']
