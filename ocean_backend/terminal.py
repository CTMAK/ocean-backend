"""Authenticated browser WebSocket relay; disconnect never stops Node-owned PTY."""
import asyncio
import json
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import WebSocketDisconnect
import psycopg
import anyio

from .auth import authenticate
from .commands import accessible_session
from .core import Problem, connect
from .rpc import Rejected, Uncertain, node_envelope

MAX_FRAME = 16384


def binding(settings, token, session_id, *, attached=False):
    with connect(settings.dsn) as db:
        actor = authenticate(db, token)
        session = accessible_session(db, actor['id'], session_id)
        if session['harness_version'] != 'terminal-v1' or session['status'] not in {'Running', 'Exited'}:
            raise Problem('TerminalUnavailable')
        worker = db.execute('SELECT * FROM workers WHERE id=%s', (session['worker_id'],)).fetchone()
        if attached:
            db.execute('UPDATE sessions SET last_attached_at=clock_timestamp() WHERE id=%s', (session_id,))
        return session, worker


def valid_origin(websocket, settings):
    origin = websocket.headers.get('origin')
    if origin is None:
        return True  # Non-browser clients must still present a valid Bearer in the first frame.
    expected_scheme = 'https' if websocket.url.scheme == 'wss' else 'http'
    same = expected_scheme + '://' + websocket.headers.get('host', '')
    return origin in settings.origins or origin == same


async def attach(websocket, session_id, settings, factory):
    if not valid_origin(websocket, settings):
        await websocket.close(code=1008)
        return
    # Per-process bound; no backend DB connection is held while awaiting the browser.
    app = websocket.app
    count = getattr(app.state, 'terminal_connections', 0)
    if count >= 32:
        await websocket.close(code=1013)
        return
    app.state.terminal_connections = count + 1
    tasks = []
    try:
        await websocket.accept()
        raw = await asyncio.wait_for(websocket.receive_text(), timeout=5)
        if len(raw) > MAX_FRAME:
            raise Problem('InvalidTerminalFrame')
        first = json.loads(raw)
        if not isinstance(first, dict) or first.get('type') != 'auth' or not isinstance(first.get('token'), str):
            raise Problem('Unauthenticated', 401)
        token = first['token']
        offset = first.get('offset', 0)
        if type(offset) is not int or not 0 <= offset <= 2**63-1:
            raise Problem('InvalidTerminalOffset')
        session, worker = await asyncio.to_thread(binding, settings, token, session_id)
        transport = factory(settings, worker, 'node')
        send_lock = asyncio.Lock()

        async def send(message):
            async with send_lock:
                await asyncio.wait_for(websocket.send_json(message), timeout=5)

        async def rpc(method, data, operation=None):
            envelope = node_envelope(worker, session, method, data, operation or uuid4(), uuid4())
            return await asyncio.to_thread(transport.call, envelope)

        # Read before confirming attach; no container creation or start occurs here.
        initial = await rpc('terminal.read', {'offset': offset})
        await asyncio.to_thread(binding, settings, token, session_id, attached=True)
        await send({'type': 'attached', 'session_id': str(session_id)})

        async def output():
            current = offset
            result = initial
            next_auth = time.monotonic() + 5
            while True:
                if time.monotonic() >= next_auth:
                    await asyncio.to_thread(binding, settings, token, session_id)
                    next_auth = time.monotonic() + 5
                if result.get('output') or result.get('truncated'):
                    await send({'type': 'output', **result})
                current = result['next_offset']
                if not result['alive']:
                    await send({'type': 'exited'})
                    return
                await asyncio.sleep(0.25)
                result = await rpc('terminal.read', {'offset': current})

        async def input():
            while True:
                raw = await websocket.receive_text()
                if len(raw) > MAX_FRAME:
                    raise Problem('InvalidTerminalFrame')
                message = json.loads(raw)
                if not isinstance(message, dict):
                    raise Problem('InvalidTerminalFrame')
                # Recheck authentication and ownership before every input/resize.
                await asyncio.to_thread(binding, settings, token, session_id)
                if message.get('type') == 'input' and set(message) == {'type', 'id', 'content'}:
                    if not isinstance(message['id'], str):
                        raise Problem('InvalidOperationID')
                    operation = UUID(message['id'])
                    if str(operation) != message['id']:
                        raise Problem('InvalidOperationID')
                    result = await rpc('terminal.input', {'content': message['content']}, operation)
                    if result.get('accepted') is not True:
                        raise Problem('TerminalInputUnconfirmed')
                    await send({'type': 'ack', 'id': str(operation)})
                elif message.get('type') == 'resize' and set(message) == {'type', 'cols', 'rows'}:
                    await rpc('terminal.resize', {'cols': message['cols'], 'rows': message['rows']})
                else:
                    raise Problem('InvalidTerminalFrame')

        tasks = [asyncio.create_task(output()), asyncio.create_task(input())]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    except (WebSocketDisconnect, asyncio.CancelledError):
        pass
    except (Problem, Rejected, Uncertain, psycopg.Error, ValueError, TypeError, KeyError, asyncio.TimeoutError) as error:
        code = error.code if isinstance(error, Problem) else 'TerminalUnavailable'
        if isinstance(error, Uncertain) or isinstance(error, Rejected) and error.code in {'OutcomeUnknown', 'TerminalInputUnconfirmed', 'OperationFailed'}:
            code = 'TerminalOutcomeUnknown'
        try:
            await websocket.send_json({'type': 'error', 'code': code})
        except (RuntimeError, WebSocketDisconnect):
            pass
    finally:
        with anyio.CancelScope(shield=True):
            for task in tasks:
                if not task.done():
                    task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            try:
                await websocket.close()
            except (RuntimeError, WebSocketDisconnect):
                pass
            app.state.terminal_connections -= 1
        # Deliberately no stop/revoke/remove: Node owns the process independently.
