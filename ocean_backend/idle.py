"""Stop idle native chats through the normal durable lifecycle, never force-unlock."""
from .commands import insert_operation


ACTIVITY_EVENTS = {'user', 'delta', 'message', 'reasoning', 'turn_started',
                   'turn_completed', 'question', 'question_closed', 'auth'}

DUE = '''SELECT s.id,s.project_id,s.epoch,s.scope,coalesce(s.created_by,p.owner_id) AS actor
    FROM sessions s JOIN projects p ON p.id=s.project_id
    JOIN chat_streams c ON c.session_id=s.id
    WHERE s.harness_version='chat-v1' AND s.status IN ('Running','Exited')
    AND s.last_activity_at < clock_timestamp() - %s * interval '1 second'
    AND c.updated_at > clock_timestamp() - interval '15 seconds'
    AND NOT EXISTS (SELECT 1 FROM chat_turns t WHERE t.session_id=s.id
        AND t.status IN ('Queued','Sending','Running','Cancelling','OutcomeUnknown'))
    AND NOT EXISTS (SELECT 1 FROM operations o WHERE o.session_id=s.id
        AND o.status IN ('Queued','Running','RecoveryRequired'))'''


def touch(db, session_id):
    db.execute("UPDATE sessions SET last_activity_at=clock_timestamp() WHERE id=%s", (session_id,))


def schedule_idle_stops(db, settings):
    timeout = settings.agent_idle_timeout
    if not timeout:
        return
    candidates = db.execute(DUE + ' ORDER BY s.last_activity_at LIMIT 64', (timeout,)).fetchall()
    for candidate in candidates:
        with db.transaction():
            # Same lock order as chat submission and manual lifecycle commands.
            db.execute('SELECT id FROM projects WHERE id=%s FOR UPDATE', (candidate['project_id'],))
            db.execute('SELECT session_id FROM chat_streams WHERE session_id=%s FOR UPDATE', (candidate['id'],))
            session = db.execute(DUE + ' AND s.id=%s', (timeout, candidate['id'])).fetchone()
            if not session:
                continue
            insert_operation(db, settings.secrets, session['actor'], 'idle/' + str(session['id']),
                             str(session['epoch']), 'session.stop', {'stop_reason': 'IdleTimeout'},
                             project=session['project_id'], session=session['id'], scope=session['scope'])
            db.execute("""UPDATE sessions SET status='Stopping',phase='closed',reason='IdleTimeout',
                revision=revision+1 WHERE id=%s""", (session['id'],))
