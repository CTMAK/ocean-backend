"""Owned, durable chat outbox/history. Browser lifetime never owns an agent process."""
import asyncio
import base64
import binascii
from datetime import datetime, UTC
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Annotated, Literal
from uuid import UUID, uuid4, uuid5

import anyio
from fastapi import Depends, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
import psycopg

from .auth import authenticate
from .commands import accessible_session
from .core import Problem, connect
from .rpc import Rejected, Uncertain, client, node_envelope
from .terminal import valid_origin
from . import agent_settings
from .idle import ACTIVITY_EVENTS, touch

MAX_ATTACHMENT = 8 * 1024 * 1024
MEDIA_TYPES = {'image/png','image/jpeg','image/webp','image/gif','application/pdf',
               'text/plain','text/markdown','application/octet-stream'}
ACTIVE = ('Queued','Sending','Running','Cancelling','OutcomeUnknown')


class Input(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Message(Input):
    text: str = Field(max_length=65536)
    attachments: list[Annotated[UUID,Field(strict=False)]] = Field(default_factory=list, max_length=8)
    model: str | None = Field(default=None,min_length=1,max_length=512)


class Upload(Input):
    filename: str = Field(min_length=1, max_length=255)
    media_type: str = Field(max_length=128)
    content: str = Field(max_length=11184812, repr=False)


class Control(Input):
    id: UUID = Field(strict=False)
    action: Literal['cancel','auth_start','auth_cancel','auth_code','answer']
    code: str | None = Field(default=None, min_length=1, max_length=2048, repr=False)
    turn_id: Annotated[UUID,Field(strict=False)] | None = None
    request_id: Annotated[UUID,Field(strict=False)] | None = None
    answers: dict[str,list[str]] = Field(default_factory=dict)


def session_for_chat(db, owner, session_id, *, live=False):
    session = accessible_session(db, owner, session_id)
    if session['harness_version'] != 'chat-v1':
        raise Problem('UseTechnicalTerminal',409)
    if live and session['status'] != 'Running':
        raise Problem('ChatUnavailable',409)
    return session


def locked_live_session(db, owner, session_id):
    session = session_for_chat(db, owner, session_id)
    db.execute('SELECT id FROM projects WHERE id=%s FOR UPDATE', (session['project_id'],))
    return session_for_chat(db, owner, session_id, live=True)


def event_label(session, sequence):
    return f'{session}/event/{sequence}'


def add_event(db, settings, session, event, source=None):
    stream = db.execute('SELECT * FROM chat_streams WHERE session_id=%s FOR UPDATE',(session,)).fetchone()
    if not stream:
        raise Problem('ChatUnavailable')
    if source is not None and source <= stream['source_sequence']:
        return
    if source is not None and source != stream['source_sequence']+1:
        raise Problem('ChatHistoryGap')
    sequence = stream['local_sequence']+1
    db.execute('''INSERT INTO chat_events(session_id,sequence,source_sequence,kind,event_secret)
                  VALUES (%s,%s,%s,%s,%s)''',(session,sequence,source,event['kind'],
                  settings.secrets.encrypt(event_label(session,sequence),event)))
    db.execute('''UPDATE chat_streams SET local_sequence=%s,source_sequence=coalesce(%s,source_sequence),
                  updated_at=clock_timestamp() WHERE session_id=%s''',(sequence,source,session))
    if event['kind'] in ACTIVITY_EVENTS:
        touch(db, session)


def public_events(db, settings, session, after, limit, *, auth_visible=True):
    rows = db.execute('''SELECT sequence,event_secret,created_at FROM chat_events WHERE session_id=%s
                         AND sequence>%s AND (%s OR kind<>'auth') ORDER BY sequence LIMIT %s''',
                      (session,after,auth_visible,limit)).fetchall()
    return [{'sequence':row['sequence'],'created_at':row['created_at'].isoformat(),
             **settings.secrets.decrypt(event_label(session,row['sequence']),row['event_secret'])} for row in rows]


def attachment_path(settings, session, attachment):
    if settings.attachment_dir is None:
        raise Problem('AttachmentsUnavailable',503)
    return Path(settings.attachment_dir) / str(session) / str(attachment)


def upload(db, settings, owner, session_id, id, body):
    if body.media_type not in MEDIA_TYPES or any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF or c in '/\\' for c in body.filename):
        raise Problem('InvalidAttachment',422)
    try:
        content = base64.b64decode(body.content,validate=True)
    except (ValueError,binascii.Error):
        raise Problem('InvalidAttachment',422) from None
    if not 0 < len(content) <= MAX_ATTACHMENT:
        raise Problem('AttachmentTooLarge',413)
    signatures = {'image/png':content.startswith(b'\x89PNG\r\n\x1a\n'),
                  'image/jpeg':content.startswith(b'\xff\xd8\xff'),
                  'image/gif':content.startswith((b'GIF87a',b'GIF89a')),
                  'image/webp':content.startswith(b'RIFF') and content[8:12]==b'WEBP'}
    if body.media_type in signatures and not signatures[body.media_type]:
        raise Problem('InvalidImage',422)
    checksum=hashlib.sha256(content).hexdigest()
    with db.transaction():
        locked_live_session(db,owner,session_id)
        db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE',(session_id,))
        previous=db.execute('SELECT * FROM chat_attachments WHERE session_id=%s AND id=%s',(session_id,id)).fetchone()
        if previous:
            if (previous['checksum'],previous['filename'],previous['media_type'])!=(checksum,body.filename,body.media_type):
                raise Problem('IdempotencyConflict',409)
            return {k:previous[k] for k in ('id','filename','media_type','size')}
        size=db.execute('SELECT coalesce(sum(size),0) AS size FROM chat_attachments WHERE session_id=%s',(session_id,)).fetchone()['size']
        if size+len(content)>64*1024*1024:
            raise Problem('AttachmentQuotaExceeded',413)
        path=attachment_path(settings,session_id,id)
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        fd,name=tempfile.mkstemp(prefix='.upload-',dir=path.parent)
        try:
            with os.fdopen(fd,'wb') as stream:
                stream.write(content);stream.flush();os.fsync(stream.fileno())
            os.replace(name,path)
            parent=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
            try:os.fsync(parent)
            finally:os.close(parent)
        finally:
            Path(name).unlink(missing_ok=True)
        db.execute('''INSERT INTO chat_attachments(session_id,id,filename,media_type,size,checksum)
                      VALUES (%s,%s,%s,%s,%s,%s)''',(session_id,id,body.filename,body.media_type,len(content),checksum))
        touch(db, session_id)
    return {'id':id,'filename':body.filename,'media_type':body.media_type,'size':len(content)}


def submit(db, settings, owner, session_id, id, body):
    try:
        if len(body.text.encode())>65536 or not ''.join(c for c in body.text if ord(c)>=32).strip() and not body.attachments:
            raise ValueError()
    except (ValueError,UnicodeError):
        raise Problem('InvalidChatMessage',422) from None
    payload={'text':body.text,'attachments':[str(x) for x in body.attachments]}
    if body.model is not None:
        if any(ord(c)<32 or 0xD800<=ord(c)<=0xDFFF for c in body.model):
            raise Problem('InvalidModel',422)
        payload['model']=body.model
    fingerprint=settings.secrets.fingerprint(payload)
    with db.transaction():
        locked_live_session(db,owner,session_id)
        db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE',(session_id,))
        previous=db.execute('SELECT fingerprint,status FROM chat_turns WHERE session_id=%s AND id=%s',(session_id,id)).fetchone()
        if previous:
            if previous['fingerprint']!=fingerprint:
                raise Problem('IdempotencyConflict',409)
            return {'id':id,'status':previous['status']}
        if db.execute('SELECT 1 FROM chat_turns WHERE session_id=%s AND status=ANY(%s)',(session_id,list(ACTIVE))).fetchone():
            raise Problem('ChatBusy',409)
        attachments=[]
        for attachment in body.attachments:
            row=db.execute('SELECT id,filename,media_type,size FROM chat_attachments WHERE session_id=%s AND id=%s',(session_id,attachment)).fetchone()
            if not row:
                raise Problem('AttachmentNotFound',404)
            attachments.append({**row,'id':str(row['id'])})
        db.execute('''INSERT INTO chat_turns(session_id,id,fingerprint,body_secret,actor_id) VALUES (%s,%s,%s,%s,%s)''',
                   (session_id,id,fingerprint,settings.secrets.encrypt(f'{session_id}/turn/{id}',payload),owner))
        if db.execute('SELECT count(*) AS count FROM chat_turns WHERE session_id=%s',(session_id,)).fetchone()['count']==1:
            title=' '.join(''.join(c if ord(c)>=32 else ' ' for c in body.text).split())[:100] or 'Вложения · '+attachments[0]['filename'][:80]
            db.execute('UPDATE sessions SET title=%s WHERE id=%s',(title,session_id))
        name=db.execute('SELECT username FROM local_credentials WHERE user_id=%s',(owner,)).fetchone()
        add_event(db,settings,session_id,{'kind':'user','turn_id':str(id),'item_id':str(id),
            'text':body.text,'data':{'actor_id':str(owner),'actor_name':name['username'] if name else None,
                                   'attachments':attachments,**({'model':body.model} if body.model else {})}})
    return {'id':id,'status':'Queued'}


def control(db, settings, owner, session_id, body, factory):
    with db.transaction():
        session=locked_live_session(db,owner,session_id)
        if body.action in {'auth_start','auth_cancel','auth_code'} and session['agent_owner_id'] != owner:
            raise Problem('Forbidden',403)
        touch(db, session_id)
    payload={}
    if body.code is not None and (body.action!='auth_code' or any(ord(c)<32 or ord(c)>126 for c in body.code)):
        raise Problem('InvalidChatControl',422)
    if body.action=='auth_code':
        if body.code is None or session['agent_type']!='claude':
            raise Problem('InvalidChatControl',422)
        payload={'code':body.code}
    if body.action=='cancel':
        if body.turn_id is None:
            raise Problem('InvalidChatControl',422)
        with db.transaction():
            db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE',(session_id,))
            turn=db.execute('SELECT status FROM chat_turns WHERE session_id=%s AND id=%s FOR UPDATE',(session_id,body.turn_id)).fetchone()
            if not turn or turn['status'] not in ACTIVE:
                return {'accepted':True}
            if turn['status']=='Queued':
                db.execute("UPDATE chat_turns SET status='Cancelled' WHERE session_id=%s AND id=%s",(session_id,body.turn_id))
                add_event(db,settings,session_id,{'kind':'turn_completed','turn_id':str(body.turn_id),'text':'','data':{'status':'cancelled'}})
                return {'accepted':True}
            db.execute("UPDATE chat_turns SET status='Cancelling' WHERE session_id=%s AND id=%s",(session_id,body.turn_id))
        payload={'turn_id':str(body.turn_id)}
    elif body.action=='answer':
        if body.request_id is None or len(body.answers)>20 or any(len(k)>256 or len(v)>20 or any(len(s)>4096 for s in v) for k,v in body.answers.items()):
            raise Problem('InvalidChatControl',422)
        payload={'request_id':str(body.request_id),'answers':body.answers}
    worker=db.execute('SELECT * FROM workers WHERE id=%s',(session['worker_id'],)).fetchone()
    transport=factory(settings,worker,'node')
    try:
        return transport.call(node_envelope(worker,session,'chat.control',{'action':body.action,'data':payload},body.id,uuid4()))
    except (Rejected,Uncertain):
        raise Problem('ChatControlUnconfirmed',502) from None


def deliver(db, settings, session, worker, transport):
    with db.transaction():
        db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE',(session['id'],))
        turn=db.execute("SELECT * FROM chat_turns WHERE session_id=%s AND status IN ('Queued','Sending') ORDER BY created_at LIMIT 1 FOR UPDATE",(session['id'],)).fetchone()
        if not turn:
            return
        db.execute("UPDATE chat_turns SET status='Sending' WHERE session_id=%s AND id=%s",(session['id'],turn['id']))
    payload=settings.secrets.decrypt(f'{session["id"]}/turn/{turn["id"]}',turn['body_secret'])
    attachments=[]
    try:
        for attachment in payload['attachments']:
            row=db.execute('SELECT * FROM chat_attachments WHERE session_id=%s AND id=%s',(session['id'],attachment)).fetchone()
            if not row:
                raise Problem('AttachmentNotFound')
            content=attachment_path(settings,session['id'],attachment).read_bytes()
            if hashlib.sha256(content).hexdigest()!=row['checksum']:
                raise Problem('AttachmentCorrupted')
            metadata={'id':str(row['id']),'filename':row['filename'],'media_type':row['media_type']}
            transport.call(node_envelope(worker,session,'chat.upload',
                {**metadata,'content':base64.b64encode(content).decode()},uuid5(turn['id'],'upload/'+attachment),uuid4()))
            attachments.append(metadata)
        result=transport.call(node_envelope(worker,session,'chat.send',{'turn_id':str(turn['id']),
            'text':payload['text'],'attachments':attachments,**({'model':payload['model']} if payload.get('model') else {})},turn['id'],uuid4()))
        if result.get('accepted') is not True:
            raise Uncertain()
        db.execute("UPDATE chat_turns SET status='Running' WHERE session_id=%s AND id=%s AND status='Sending'",(session['id'],turn['id']))
    except (Rejected,Uncertain,Problem,OSError) as error:
        uncertain=isinstance(error,Uncertain) or isinstance(error,Rejected) and error.code in {'OutcomeUnknown','OperationFailed','ChatInputUnconfirmed','Unavailable'}
        status='OutcomeUnknown' if uncertain else 'Failed'
        code='ChatDeliveryUnconfirmed' if uncertain else 'ChatDeliveryFailed'
        with db.transaction():
            db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE',(session['id'],))
            db.execute('UPDATE chat_turns SET status=%s,error_code=%s WHERE session_id=%s AND id=%s AND status IN (\'Sending\',\'Cancelling\')',
                       (status,code,session['id'],turn['id']))
            add_event(db,settings,session['id'],{'kind':'delivery_error','turn_id':str(turn['id']),
                'text':'Доставка сообщения не подтверждена. Повторно оно не отправлялось.' if uncertain else 'Агент не принял сообщение.',
                'data':{'code':code,'status':status}})


def ingest(db, settings, session, result):
    events=result.get('events')
    if not isinstance(events,list) or len(events)>100:
        raise Problem('InvalidChatEvent')
    with db.transaction():
        db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE',(session['id'],))
        for raw in events:
            source=raw.get('sequence')
            if type(source) is not int or source<1:
                raise Problem('InvalidChatEvent')
            event={k:v for k,v in raw.items() if k in {'kind','turn_id','item_id','text','data'}}
            if not isinstance(event.get('kind'),str) or not isinstance(event.get('text',''),str) or not isinstance(event.get('data',{}),dict):
                raise Problem('InvalidChatEvent')
            add_event(db,settings,session['id'],event,source)
            try:
                turn=UUID(event.get('turn_id') or '')
            except (ValueError,TypeError,AttributeError):
                turn=None
            if turn and event['kind']=='turn_completed':
                state={'completed':'Completed','cancelled':'Cancelled'}.get(event['data'].get('status'),'Failed')
                db.execute('UPDATE chat_turns SET status=%s WHERE session_id=%s AND id=%s',(state,session['id'],turn))
            if event['kind']=='auth' and event['data'].get('logged_in') is True:
                if session['agent_type']=='claude' and event['data'].get('account_type')=='claudeai':
                    agent_settings.claude_account(db,settings,session['agent_owner_id'])
                if session['agent_type']=='opencode' and event['data'].get('account_model'):
                    agent_settings.opencode_account(db,settings,session['agent_owner_id'],event['data']['account_model'])
                db.execute('''INSERT INTO agent_connections(user_id,agent_type,connected) VALUES (%s,%s,true)
                    ON CONFLICT(user_id,agent_type) DO UPDATE SET connected=true,updated_at=clock_timestamp()''',
                    (session['agent_owner_id'],session['agent_type']))
        alive=result.get('alive') is True
        db.execute('UPDATE chat_streams SET native_alive=%s,updated_at=clock_timestamp() WHERE session_id=%s',
                   (alive or result.get('has_more') is True,session['id']))
        if not alive and not result.get('has_more'):
            ended=db.execute("UPDATE chat_turns SET status='Failed',error_code='AgentExited' WHERE session_id=%s AND status=ANY(%s) RETURNING id",
                       (session['id'],list(ACTIVE))).fetchall()
            for turn in ended:
                add_event(db,settings,session['id'],{'kind':'turn_completed','turn_id':str(turn['id']),'text':'','data':{'status':'failed','code':'AgentExited'}})


def tick(db, settings, factory):
    sessions=db.execute('''SELECT s.*,coalesce(s.created_by,p.owner_id) AS agent_owner_id,c.source_sequence FROM sessions s
        JOIN projects p ON p.id=s.project_id JOIN chat_streams c ON c.session_id=s.id
        WHERE s.harness_version='chat-v1' AND (s.status IN ('Running','Exited') OR s.status='Stopped' AND c.native_alive)
        ORDER BY c.updated_at LIMIT 8''').fetchall()
    for session in sessions:
        worker=db.execute('SELECT * FROM workers WHERE id=%s',(session['worker_id'],)).fetchone()
        try:
            transport=factory(settings,worker,'node')
            if hasattr(transport,'timeout'):
                transport.timeout=min(transport.timeout,3)
            result=transport.call(node_envelope(worker,session,'chat.read',{'after':session['source_sequence'],'limit':64},uuid4(),uuid4()))
            ingest(db,settings,session,result)
            if session['status']=='Running' and result.get('alive'):
                if hasattr(transport,'timeout'):
                    transport.timeout=settings.timing.node_timeout
                deliver(db,settings,session,worker,transport)
            db.execute("DELETE FROM diagnostics WHERE kind='chat' AND resource=%s",(str(session['id']),))
        except (Rejected,Uncertain,Problem,OSError):
            db.execute('''INSERT INTO diagnostics(kind,resource,code) VALUES ('chat',%s,'ChatTransportUnavailable')
                          ON CONFLICT(kind,resource) DO NOTHING''',(str(session['id']),))


async def socket(websocket, session_id, settings):
    if not valid_origin(websocket,settings):
        await websocket.close(code=1008);return
    count=getattr(websocket.app.state,'chat_connections',0)
    if count>=32:
        await websocket.close(code=1013);return
    websocket.app.state.chat_connections=count+1
    def read(token,after,mark_attached=False):
        with connect(settings.dsn) as db:
            user=authenticate(db,token)
            session=session_for_chat(db,user['id'],session_id)
            if mark_attached:
                with db.transaction():
                    db.execute('SELECT id FROM projects WHERE id=%s FOR UPDATE', (session['project_id'],))
                    session=session_for_chat(db,user['id'],session_id)
                    db.execute('UPDATE sessions SET last_attached_at=clock_timestamp() WHERE id=%s',(session_id,))
                    if session['status']=='Running':
                        touch(db, session_id)
            stream=db.execute('SELECT * FROM chat_streams WHERE session_id=%s',(session_id,)).fetchone()
            turns=db.execute('SELECT id,status,error_code FROM chat_turns WHERE session_id=%s AND status=ANY(%s)',(session_id,list(ACTIVE))).fetchall()
            return public_events(db,settings,session_id,after,64,auth_visible=session['agent_owner_id']==user['id']),session,stream,turns
    try:
        await websocket.accept()
        raw=await asyncio.wait_for(websocket.receive_text(),5)
        if len(raw)>4096:
            raise Problem('InvalidChatFrame',422)
        first=json.loads(raw)
        if not isinstance(first,dict) or first.get('type')!='auth' or not isinstance(first.get('token'),str):
            raise Problem('Unauthenticated',401)
        token=first['token'];after=first.get('after',0)
        if type(after) is not int or not 0<=after<2**63:
            raise Problem('InvalidChatCursor',422)
        attached=False
        previous_state=None
        while True:
            events,session,stream,turns=await asyncio.to_thread(read,token,after,not attached)
            if not attached:
                await websocket.send_json({'type':'attached','session_id':str(session_id)})
                attached=True
            for event in events:
                await asyncio.wait_for(websocket.send_json({'type':'event','event':event}),5)
                after=event['sequence']
            state={'type':'state','status':session['status'],'alive':stream['native_alive'],
                   'agent_connected':(datetime.now(UTC)-stream['updated_at']).total_seconds()<15,
                   'turns':[{'id':str(t['id']),'status':t['status'],'error_code':t['error_code']} for t in turns]}
            if state!=previous_state:
                await websocket.send_json(state);previous_state=state
            if not events and session['status'] not in {'Running','Exited'} and not stream['native_alive']:
                break
            # Reading also detects browser disconnect; browser sends only keepalive after auth.
            if not events:
                try:
                    incoming=await asyncio.wait_for(websocket.receive_text(),.4)
                    if len(incoming)>128 or json.loads(incoming)!={'type':'ping'}:
                        raise Problem('InvalidChatFrame',422)
                except asyncio.TimeoutError:
                    pass
    except (WebSocketDisconnect,asyncio.CancelledError):
        pass
    except (Problem,ValueError,TypeError,KeyError,psycopg.Error,asyncio.TimeoutError) as error:
        try:await websocket.send_json({'type':'error','code':error.code if isinstance(error,Problem) else 'ChatUnavailable'})
        except (RuntimeError,WebSocketDisconnect):pass
    finally:
        with anyio.CancelScope(shield=True):
            websocket.app.state.chat_connections-=1
            try:await websocket.close()
            except (RuntimeError,WebSocketDisconnect):pass


def mount_routes(app, settings, actor, database):
    prefix='/api/v1'

    @app.get(prefix+'/agent-connections')
    def connections(user=Depends(actor),db=Depends(database)):
        known={row['agent_type']:row['connected'] for row in db.execute('SELECT agent_type,connected FROM agent_connections WHERE user_id=%s',(user['id'],))}
        return {'items':[{'agent_type':agent,'connected':known.get(agent,False),
                          'configured':agent_settings.read(settings,user['id'],agent)['configured'],
                          'account_login':True,'device_login':agent in {'codex','opencode'}} for agent in agent_settings.FILES]}

    @app.get(prefix+'/sessions/{session_id}/chat/events')
    def events(session_id: UUID,after: Annotated[int,Query(ge=0)]=0,limit: Annotated[int,Query(ge=1,le=100)]=64,
               user=Depends(actor),db=Depends(database)):
        session=session_for_chat(db,user['id'],session_id)
        return {'items':public_events(db,settings,session_id,after,limit,auth_visible=session['agent_owner_id']==user['id'])}

    @app.put(prefix+'/sessions/{session_id}/chat/messages/{message_id}',status_code=202)
    def send(session_id: UUID,message_id: UUID,body: Message,user=Depends(actor),db=Depends(database)):
        return submit(db,settings,user['id'],session_id,message_id,body)

    @app.put(prefix+'/sessions/{session_id}/chat/attachments/{attachment_id}')
    def attach_file(session_id: UUID,attachment_id: UUID,body: Upload,user=Depends(actor),db=Depends(database)):
        return upload(db,settings,user['id'],session_id,attachment_id,body)

    @app.get(prefix+'/sessions/{session_id}/chat/attachments/{attachment_id}')
    def download(session_id: UUID,attachment_id: UUID,user=Depends(actor),db=Depends(database)):
        session_for_chat(db,user['id'],session_id)
        row=db.execute('SELECT * FROM chat_attachments WHERE session_id=%s AND id=%s',(session_id,attachment_id)).fetchone()
        if not row:
            raise Problem('NotFound',404)
        path=attachment_path(settings,session_id,attachment_id)
        if not path.is_file():
            raise Problem('AttachmentUnavailable',503)
        return FileResponse(path,media_type=row['media_type'],filename=row['filename'])

    @app.post(prefix+'/sessions/{session_id}/chat/control',status_code=202)
    def action(session_id: UUID,body: Control,user=Depends(actor),db=Depends(database)):
        from . import api
        return control(db,settings,user['id'],session_id,body,api.client)

    @app.websocket(prefix+'/sessions/{session_id}/chat')
    async def chat_socket(websocket: WebSocket,session_id: UUID):
        await socket(websocket,session_id,settings)
