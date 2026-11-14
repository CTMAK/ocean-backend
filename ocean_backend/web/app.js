'use strict';
const $ = id => document.getElementById(id);
let token = sessionStorage.getItem('ocean-token') || '';
let socket = null, selected = null, terminal = null, fit = null;
let reconnectTimer = null, reconnectAllowed = false, opening = 0, inputBuffer = '', inputTimer = null;
const offsets = new Map();
let sessionListRequest = 0;
const message = text => { $('status').textContent = text; };
async function api(path, options = {}) {
  const headers = { ...options.headers, Authorization: `Bearer ${token}` };
  if (options.body) headers['Content-Type'] = 'application/json';
  if (['POST','PUT','DELETE'].includes(options.method) && !path.includes('/auth/')) headers['Idempotency-Key'] = crypto.randomUUID();
  const response = await fetch('/api/v1' + path, {...options, headers});
  const data = response.status === 204 ? null : await response.json();
  if (!response.ok) throw new Error(data?.code || `HTTP ${response.status}`);
  return { data, response };
}
function detach() {
  reconnectAllowed = false; opening++;
  clearTimeout(reconnectTimer); clearTimeout(inputTimer); inputBuffer = '';
  if (socket) { socket.onclose = null; socket.close(); socket = null; }
}
function ensureTerminal() {
  if (terminal) return;
  terminal = new Terminal({cursorBlink:true, fontSize:14, scrollback:4000, theme:{background:'#0b111a'}});
  fit = new FitAddon.FitAddon(); terminal.loadAddon(fit); terminal.open($('terminal'));
  terminal.onData(data => {
    if (!socket || socket.readyState !== WebSocket.OPEN) return;
    inputBuffer += data;
    if (!inputTimer) inputTimer = setTimeout(() => {
      inputTimer = null;
      const bytes = new TextEncoder().encode(inputBuffer); inputBuffer = '';
      // Bound each input RPC; never automatically resend unconfirmed input.
      for (let start = 0; start < bytes.length; start += 8192) {
        const part = bytes.subarray(start, start+8192);
        if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({type:'input', id:crypto.randomUUID(), content:btoa(String.fromCharCode(...part))}));
      }
    }, 20);
  });
  terminal.onResize(({cols,rows}) => {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({type:'resize', cols:Math.min(500,cols), rows:Math.min(500,rows)}));
  });
  window.addEventListener('resize', () => fit.fit());
}
function connectTerminal(session, reset = true) {
  detach(); selected = session; reconnectAllowed = true;
  ensureTerminal();
  if (reset) { terminal.reset(); offsets.set(session.id,0); }
  $('session-title').textContent = `${session.title} · ${session.agent_type} · ${session.scope || '/'}`;
  $('reconnect').disabled = false; $('stop').disabled = !['Running','Exited'].includes(session.status);
  const generation = opening;
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/v1/sessions/${session.id}/terminal`);
  socket = ws;
  let authenticated = false;
  ws.onopen = () => ws.send(JSON.stringify({type:'auth',token,offset:offsets.get(session.id)||0}));
  ws.onmessage = event => {
    if (generation !== opening) return;
    const data = JSON.parse(event.data);
    if (data.type === 'attached') { authenticated=true; message('Подключено. Закрытие вкладки не завершит сессию.'); fit.fit(); terminal.focus(); ws.send(JSON.stringify({type:'resize',cols:terminal.cols,rows:terminal.rows})); }
    if (data.type === 'output') {
      if (data.truncated) terminal.writeln('\r\n[Часть старого вывода уже недоступна]\r\n');
      terminal.write(Uint8Array.from(atob(data.output), c => c.charCodeAt(0)));
      offsets.set(session.id,data.next_offset);
    }
    if (data.type === 'error') { reconnectAllowed=false; message(`Терминал: ${data.code}. Неподтверждённый ввод не повторяется.`); }
    if (data.type === 'exited') { reconnectAllowed=false; message('Агент завершил процесс. Можно завершить сессию и освободить каталог.'); }
  };
  ws.onclose = () => {
    if (generation !== opening) return;
    if (reconnectAllowed && authenticated) { message('Соединение потеряно. Подключаемся к той же сессии…'); reconnectTimer=setTimeout(() => connectTerminal(session,false),2000); }
    else if (!authenticated) message('Не удалось подключиться. Обновите список сессий или войдите заново.');
  };
}
async function loadProjects() {
  const {data} = await api('/projects?limit=100');
  $('project').replaceChildren();
  for (const project of data.items) { const option=document.createElement('option'); option.value=project.id; option.textContent=project.name; $('project').append(option); }
  if (!data.items.length) message('Проектов пока нет. Создайте проект через основной интерфейс или API.');
  await loadSessions();
}
async function loadSessions() {
  const request=++sessionListRequest;
  const project=$('project').value; if (!project) { $('sessions').replaceChildren(); return; }
  const fragment=document.createDocumentFragment();
  let cursor=null;
  do {
    const {data}=await api(`/projects/${project}/sessions?limit=100${cursor?'&cursor='+cursor:''}`);
    if(request!==sessionListRequest || project!==$('project').value) return;
    for (const session of data.items) {
      const button=document.createElement('button'); const title=document.createElement('span'); title.textContent=session.title;
      const detail=document.createElement('small'); detail.textContent=`${session.agent_type} · ${session.scope||'/'} · ${session.status}`;
      const id=document.createElement('small'); id.textContent=session.id;
      button.append(title,detail,id); button.disabled=session.harness_version!=='terminal-v1' || !['Running','Exited','RecoveryRequired'].includes(session.status);
      button.onclick=() => {
        if(session.status==='RecoveryRequired') {
          detach(); selected=session; ensureTerminal();
          $('session-title').textContent=`${session.title} · ${session.agent_type} · ${session.scope||'/'}`;
          $('stop').disabled=false; $('reconnect').disabled=true;
          message('Состояние сессии требует проверки. Можно запросить её завершение; каталог освободится после подтверждения остановки.');
        } else connectTerminal(session);
      }; fragment.append(button);
    }
    cursor=data.next_cursor;
  } while(cursor);
  if(request===sessionListRequest && project===$('project').value) $('sessions').replaceChildren(fragment);
}
async function waitOperation(result) {
  const path=result.data.status_url.replace('/api/v1','');
  for (let i=0;i<240;i++) {
    const {data}=await api(path);
    if(data.status==='Succeeded') return data.result;
    if(['Failed','RecoveryRequired'].includes(data.status)) throw new Error(data.error?.code||data.status);
    await new Promise(resolve=>setTimeout(resolve,1000));
  }
  throw new Error('Операция продолжается. Обновите список позже.');
}
function loggedIn() { $('login').hidden=true; $('app').hidden=false; $('logout').hidden=false; }
$('login-form').onsubmit=async event => { event.preventDefault(); try {
  const {data}=await api('/auth/login',{method:'POST',body:JSON.stringify({username:$('username').value,password:$('password').value})});
  token=data.access_token; sessionStorage.setItem('ocean-token',token); $('password').value=''; loggedIn(); await loadProjects();
} catch(error) { message(error.message); } };
$('new-session').onsubmit=async event => { event.preventDefault(); $('create').disabled=true; try {
  if (!$('project').value) throw new Error('Выберите проект'); message('Запускаем агента…');
  const result=await waitOperation(await api(`/projects/${$('project').value}/sessions`,{method:'POST',body:JSON.stringify({path:$('directory').value,title:$('title').value,agent_type:$('agent').value})}));
  const {data}=await api(`/sessions/${result.session_id}`); await loadSessions(); connectTerminal(data);
} catch(error) { message(error.message); } finally { $('create').disabled=false; } };
$('stop').onclick=async () => { if(!selected) return; const session=selected; $('stop').disabled=true; try {
  detach(); await waitOperation(await api(`/sessions/${session.id}/stop`,{method:'POST'})); message('Сессия завершена. Каталог освобождён.'); await loadSessions();
} catch(error) { message(error.message); } };
$('reconnect').onclick=() => selected && connectTerminal(selected);
$('refresh').onclick=() => loadSessions().catch(e=>message(e.message));
$('project').onchange=() => { detach(); selected=null; $('stop').disabled=true; $('reconnect').disabled=true; loadSessions().catch(e=>message(e.message)); };
$('logout').onclick=async () => { detach(); try {await api('/auth/logout',{method:'POST'});} catch {} token='';sessionStorage.removeItem('ocean-token');location.reload(); };
window.addEventListener('pagehide', detach);
if(token) api('/auth/me').then(async()=>{loggedIn();await loadProjects();}).catch(()=>{sessionStorage.removeItem('ocean-token');token='';});
