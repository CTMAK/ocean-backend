"""PostgreSQL lifecycle checks: meaningful inactivity, busy turns and fencing."""
from dataclasses import replace
from uuid import uuid4

import pytest

from ocean_backend.chat import ACTIVE, tick, ingest
from ocean_backend.idle import schedule_idle_stops
from tests.test_backend import lab  # noqa: F401
from tests.test_chat import launch
from tests.test_terminal import launch as terminal_launch, setup


def old(lab, session, seconds=301):
    lab.db.execute("UPDATE sessions SET last_activity_at=clock_timestamp()-%s*interval '1 second' WHERE id=%s", (seconds,session))


def status(lab, session):
    return lab.db.execute('SELECT * FROM sessions WHERE id=%s',(session,)).fetchone()


def ready(lab):
    project=lab.project()
    session=launch(lab,project)
    tick(lab.db,lab.settings,lab.service.factory)
    return project,session


def stop_operation(lab, session):
    return lab.db.execute("SELECT id FROM operations WHERE session_id=%s AND kind='session.stop'",(session,)).fetchone()


def test_five_minutes_stop_once_releases_capacity_and_keeps_history(lab):
    project,session=ready(lab)
    old(lab,session,299)
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'
    old(lab,session)
    schedule_idle_stops(lab.db,lab.settings)
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Stopping'
    operation=stop_operation(lab,session)
    assert lab.db.execute("SELECT count(*) AS n FROM operations WHERE kind='session.stop'").fetchone()['n']==1
    assert lab.db.execute('SELECT count(*) AS n FROM reservations').fetchone()['n']==1
    assert lab.complete(operation['id'])['status']=='Succeeded'
    view=lab.request('GET',f'/sessions/{session}').json()
    assert view['status']=='Stopped' and view['reason']=='IdleTimeout' and view['fenced']
    assert view['last_activity_at'] and view['stopped_at']
    assert lab.db.execute('SELECT count(*) AS n FROM reservations').fetchone()['n']==0
    assert lab.db.execute('SELECT count(*) AS n FROM directory_locks').fetchone()['n']==0
    assert lab.request('GET',f'/sessions/{session}/chat/events').json()['items']
    # Resume the same UUID and do not immediately expire it again.
    result=lab.complete(lab.accept('POST',f'/sessions/{session}/resume',json={}))
    assert result['status']=='Succeeded'
    tick(lab.db,lab.settings,lab.service.factory)
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'
    assert status(lab,session)['reason'] is None


@pytest.mark.parametrize('turn_status',ACTIVE)
def test_active_or_uncertain_turn_is_never_stopped_for_inactivity(lab,turn_status):
    _,session=ready(lab)
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'long running task'}).status_code==202
    lab.db.execute('UPDATE chat_turns SET status=%s WHERE session_id=%s',(turn_status,session))
    old(lab,session,7200)
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running' and stop_operation(lab,session) is None


def test_real_turn_completion_starts_a_new_full_grace_period(lab):
    _,session=ready(lab)
    assert lab.request('PUT',f'/sessions/{session}/chat/messages/{uuid4()}',json={'text':'task'}).status_code==202
    tick(lab.db,lab.settings,lab.service.factory)
    old(lab,session,3600)
    tick(lab.db,lab.settings,lab.service.factory)
    assert lab.db.execute('SELECT status FROM chat_turns WHERE session_id=%s',(session,)).fetchone()['status']=='Completed'
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'
    assert lab.db.execute("SELECT last_activity_at>clock_timestamp()-interval '2 seconds' AS recent FROM sessions WHERE id=%s",(session,)).fetchone()['recent']


def test_background_polling_does_not_keep_idle_chat_alive(lab):
    _,session=ready(lab)
    old(lab,session)
    before=status(lab,session)['last_activity_at']
    tick(lab.db,lab.settings,lab.service.factory)
    assert status(lab,session)['last_activity_at']==before
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Stopping'


def test_socket_keepalive_does_not_keep_idle_chat_alive(lab):
    project,http,token=setup(lab)
    session=launch(lab,project)
    tick(lab.db,lab.settings,lab.service.factory)
    with http, http.websocket_connect(f'/api/v1/sessions/{session}/chat') as ws:
        ws.send_json({'type':'auth','token':token})
        assert ws.receive_json()['type']=='attached'
        old(lab,session)
        before=status(lab,session)['last_activity_at']
        ws.send_json({'type':'ping'})
        while ws.receive_json()['type']!='state':pass
        schedule_idle_stops(lab.db,lab.settings)
        assert status(lab,session)['last_activity_at']==before
        assert status(lab,session)['status']=='Stopping'


@pytest.mark.parametrize('activity',['message','upload','control'])
def test_user_activity_refreshes_idle_deadline(lab,activity):
    _,session=ready(lab)
    old(lab,session)
    base=f'/sessions/{session}/chat'
    if activity=='message':
        response=lab.request('PUT',base+'/messages/'+str(uuid4()),json={'text':'new task'})
    elif activity=='upload':
        response=lab.request('PUT',base+'/attachments/'+str(uuid4()),json={
            'filename':'note.txt','media_type':'text/plain','content':'dGVzdA=='})
    else:
        response=lab.request('POST',base+'/control',json={'id':str(uuid4()),'action':'auth_start'})
    assert response.status_code in {200,201,202},response.text
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'


def test_unknown_transport_and_pending_operations_keep_capacity_reserved(lab):
    _,session=ready(lab)
    old(lab,session)
    lab.db.execute("UPDATE chat_streams SET updated_at=clock_timestamp()-interval '1 minute'")
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'
    tick(lab.db,lab.settings,lab.service.factory)
    renewal=lab.accept('POST',f'/sessions/{session}/stop',json={})
    # Ordinary lifecycle already owns the session; no competing idle-stop command.
    schedule_idle_stops(lab.db,lab.settings)
    assert str(stop_operation(lab,session)['id'])==renewal


def test_failed_stop_does_not_release_slot_or_scope(lab):
    _,session=ready(lab)
    old(lab,session)
    schedule_idle_stops(lab.db,lab.settings)
    lab.service.reject['session.terminal_stop']='OperationFailed'
    assert lab.complete(stop_operation(lab,session)['id'])['status']=='RecoveryRequired'
    assert lab.db.execute('SELECT count(*) AS n FROM reservations').fetchone()['n']==1
    assert lab.db.execute('SELECT count(*) AS n FROM directory_locks').fetchone()['n']==1


def test_disabled_policy_and_technical_terminal_are_not_expired(lab):
    _,session=ready(lab)
    old(lab,session)
    schedule_idle_stops(lab.db,replace(lab.settings,agent_idle_timeout=0))
    assert status(lab,session)['status']=='Running'
    lab.complete(lab.accept('POST',f'/sessions/{session}/stop',json={}))
    project=lab.project()
    terminal=terminal_launch(lab,project)
    old(lab,terminal,7200)
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,terminal)['status']=='Running'



def test_file_write_in_active_scope_counts_as_activity(lab):
    from tests.test_live_file_write import enable_writer
    project,session=ready(lab)
    enable_writer(lab,project,session)
    old(lab,session)
    operation=lab.accept('PUT',f'/projects/{project}/files/content?path=notes/idle.txt',
                         json={'content':'aGVsbG8=','expected_revision':None})
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'
    assert lab.complete(operation)['status']=='Succeeded'
    schedule_idle_stops(lab.db,lab.settings)
    assert status(lab,session)['status']=='Running'


def test_concurrent_message_and_idle_stop_cannot_start_work_in_stopping_session(lab):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from ocean_backend.core import connect,Problem
    from ocean_backend.chat import submit,Message
    _,session=ready(lab)
    old(lab,session)
    actor=status(lab,session)['created_by']
    barrier=threading.Barrier(2)
    def stop():
        with connect(lab.settings.dsn) as db:
            db.execute("SET lock_timeout='5s'")
            barrier.wait(timeout=5)
            schedule_idle_stops(db,lab.settings)
    def message():
        with connect(lab.settings.dsn) as db:
            db.execute("SET lock_timeout='5s'")
            barrier.wait(timeout=5)
            try:
                submit(db,lab.settings,actor,session,uuid4(),Message(text='concurrent user action'))
                return True
            except Problem as error:
                assert error.code=='ChatUnavailable'
                return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        stopping=pool.submit(stop)
        submitted=pool.submit(message).result(timeout=10)
        stopping.result(timeout=10)
    assert status(lab,session)['status']==('Running' if submitted else 'Stopping')
    assert bool(lab.db.execute('SELECT 1 FROM chat_turns WHERE session_id=%s',(session,)).fetchone())==submitted
