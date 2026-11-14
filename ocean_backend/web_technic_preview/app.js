'use strict';
const $ = id => document.getElementById(id);
let token = sessionStorage.getItem('ocean-token') || '';
let socket = null, selected = null, terminal = null, fit = null;
let reconnectTimer = null, reconnectAllowed = false, opening = 0, inputBuffer = '', inputTimer = null;
let inputReady = false, reconnectAttempts = 0, stableTimer = null;
const offsets = new Map();
let sessionListRequest = 0;
const message = text => { $('status').textContent = text; };
async function api(path, options = {}) {
  const headers = { ...options.headers, Authorization: `Bearer ${token}` };
  if (options.body) headers['Content-Type'] = 'application/json';
  if (['POST','PUT','DELETE'].includes(options.method) && !path.includes('/auth/')) headers['Idempotency-Key'] = crypto.randomUUID();
  const response = await fetch('/api/v1' + path, {...options, headers});
  const data = response.status === 204 ? null : await response.json();
  if (!response.ok) throw new Error(data?.message && data.message !== 'Запрос не выполнен' ? data.message : data?.code || `HTTP ${response.status}`);
  return { data, response };
}
function detach() {
  reconnectAllowed = false; opening++; window.OceanChat?.disconnect();
  clearTimeout(reconnectTimer); clearTimeout(inputTimer); clearTimeout(stableTimer);
  inputTimer = null; inputBuffer = ''; inputReady = false; $('escape').disabled = true;
  if (socket) { socket.onclose = null; socket.close(); socket = null; }
}
function sendInput(data) {
  if (!inputReady || socket?.readyState !== WebSocket.OPEN) return;
  inputBuffer += data;
  if (inputTimer) return;
  const ws = socket;
  inputTimer = setTimeout(() => {
    inputTimer = null;
    const bytes = new TextEncoder().encode(inputBuffer); inputBuffer = '';
    // Bound each input RPC; never automatically resend unconfirmed input.
    for (let start = 0; start < bytes.length; start += 8192) {
      const part = bytes.subarray(start, start+8192);
      if (inputReady && ws === socket && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({type:'input', id:crypto.randomUUID(), content:btoa(String.fromCharCode(...part))}));
    }
  }, 20);
}
function openTerminalLink(event, uri) {
  const url = new URL(uri);
  if (!['http:', 'https:'].includes(url.protocol)) return;
  event.preventDefault();
  window.open(url.href, '_blank', 'noopener,noreferrer');
}
function wrappedTerminalLinks(y, callback) {
  // TUIs such as Codex redraw wrapped URLs with cursor movement, so xterm
  // cannot mark those rows as soft wraps. Reassemble URL-only continuations
  // at the right margin before the standard single-line link provider runs.
  const buffer=terminal.buffer.active, links=[];
  for(let row=Math.max(0,y-32);row<y;row++) {
    const line=buffer.getLine(row)?.translateToString(true)||'';
    const match=/https?:\/\/[^\s"'<>`]+/.exec(line);
    if(!match || !match[0].includes('?') || match.index+match[0].length!==line.length || line.length<40)continue;
    const following=buffer.getLine(row+1)?.translateToString(true)||'';
    // Preserve the TUI's original wrap width even after browser resizing.
    if(terminal.cols-line.length>8 && following.length<line.length-8)continue;
    let uri=match[0], end=row, endX=line.length;
    while(end+1<buffer.length && end-row<32 && uri.length<8192) {
      const next=buffer.getLine(end+1)?.translateToString(true)||'', part=next.trimStart();
      if(!part || /[\s"'<>`]/.test(part) || /^https?:\/\//.test(part) || next.length-part.length>match.index || next.length>line.length)break;
      uri+=part; end++; endX=next.length;
      if(line.length-next.length>8)break;
    }
    if(end===row || y-1>end)continue;
    try { new URL(uri); } catch { continue; }
    links.push({text:uri,range:{start:{x:match.index+1,y:row+1},end:{x:endX,y:end+1}},activate:openTerminalLink});
  }
  callback(links);
}
function ensureTerminal() {
  if (terminal) return;
  terminal = new Terminal({cursorBlink:true, fontSize:14, scrollback:4000, theme:{background:'#0b111a'}});
  fit = new FitAddon.FitAddon(); terminal.loadAddon(fit); terminal.open($('terminal'));
  terminal.registerLinkProvider({provideLinks:wrappedTerminalLinks});
  terminal.loadAddon(new WebLinksAddon.WebLinksAddon(openTerminalLink));
  terminal.options.linkHandler = {activate:openTerminalLink};
  terminal.onData(sendInput);
  terminal.attachCustomKeyEventHandler(event => {
    if (event.key !== 'Escape' || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return true;
    if (event.type === 'keydown') sendInput('\x1b');
    event.preventDefault();
    return false;
  });
  terminal.onResize(({cols,rows}) => {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify({type:'resize', cols:Math.min(500,cols), rows:Math.min(500,rows)}));
  });
  window.addEventListener('resize', () => fit.fit());
  new ResizeObserver(() => fit.fit()).observe($('terminal'));
}
function connectTerminal(session, reset = true) {
  if(session.harness_version==='chat-v1' && window.OceanChat)return window.OceanChat.attach(session,reset);
  if(window.OceanChat){$('chat-panel').hidden=true;$('terminal-panel').hidden=false;}
  detach(); selected = session; reconnectAllowed = true;
  if (reset) reconnectAttempts = 0;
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
    if (data.type === 'attached') { authenticated=true; inputReady=true; $('escape').disabled=false; stableTimer=setTimeout(()=>{reconnectAttempts=0;},10000); message('Подключено. Закрытие вкладки не завершит сессию.'); fit.fit(); terminal.focus(); ws.send(JSON.stringify({type:'resize',cols:terminal.cols,rows:terminal.rows})); }
    if (data.type === 'output') {
      if (data.truncated) terminal.writeln('\r\n[Часть старого вывода уже недоступна]\r\n');
      terminal.write(Uint8Array.from(atob(data.output), c => c.charCodeAt(0)));
      offsets.set(session.id,data.next_offset);
    }
    if (data.type === 'error') {
      inputReady=false; $('escape').disabled=true;
      reconnectAllowed=['TerminalUnavailable','TerminalOutcomeUnknown'].includes(data.code);
      message(`Соединение с терминалом прервано (${data.code}). Неподтверждённый ввод не повторяется.`);
    }
    if (data.type === 'exited') { reconnectAllowed=false; inputReady=false; $('escape').disabled=true; message('Агент завершил процесс. Можно завершить сессию и освободить каталог.'); }
  };
  ws.onclose = () => {
    if (generation !== opening) return;
    inputReady=false; $('escape').disabled=true; clearTimeout(stableTimer);
    clearTimeout(inputTimer); inputTimer=null; inputBuffer='';
    if (reconnectAllowed && reconnectAttempts < 3) { reconnectAttempts++; message(`Соединение потеряно. Подключаемся к той же сессии… (${reconnectAttempts}/3). Неподтверждённый ввод не повторяется.`); reconnectTimer=setTimeout(() => connectTerminal(session,false),2000); }
    else if (reconnectAllowed) message('Не удалось восстановить соединение. Сессия не останавливалась. Нажмите «Подключиться», чтобы повторить.');
    else if (!authenticated) message('Не удалось подключиться. Обновите список сессий или войдите заново.');
  };
}
async function loadProjects() {
  const {data} = await api('/projects?limit=100');
  $('project').replaceChildren();
  for (const project of data.items) { const option=document.createElement('option'); option.value=project.id; option.textContent=project.name; $('project').append(option); }
  if (!data.items.length) message('Проектов пока нет. Создайте проект через основной интерфейс или API.');
  await Promise.all([loadSessions(), loadFiles(), loadAgentSettings()]);
}
async function loadSessions() {
  if(window.OceanChat)return window.OceanChat.loadHistory();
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
  $('session-create').open=false;
} catch(error) { message(error.message); } finally { $('create').disabled=false; } };
$('stop').onclick=async () => { if(!selected) return; const session=selected; $('stop').disabled=true; try {
  detach(); await waitOperation(await api(`/sessions/${session.id}/stop`,{method:'POST'})); message('Сессия завершена. Каталог освобождён.'); if(window.OceanChat?.session?.id===session.id){window.OceanChat.session.status='Stopped';window.OceanChat.nativeAlive=false;window.OceanChat.busy=false;window.OceanChat.updateButtons();} await loadSessions();
} catch(error) { message(error.message); } };
$('reconnect').onclick=() => selected && connectTerminal(selected);
$('escape').onclick=() => { sendInput('\x1b'); terminal?.focus(); };
$('refresh').onclick=() => loadSessions().catch(e=>message(e.message));
$('project').onchange=() => { detach(); selected=null; fileDirectory=''; $('stop').disabled=true; $('reconnect').disabled=true; closeFile(); window.OceanChat?.projectChanged(); Promise.all([loadSessions(),loadFiles()]).catch(e=>message(e.message)); };
$('logout').onclick=async () => { detach(); try {await api('/auth/logout',{method:'POST'});} catch {} token='';sessionStorage.removeItem('ocean-token');location.reload(); };
window.addEventListener('pagehide', detach);
function restoreLogin(){if(token)api('/auth/me').then(()=>{loggedIn();loadProjects().catch(error=>message(error.message));},()=>{sessionStorage.removeItem('ocean-token');token='';});}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',restoreLogin);else restoreLogin();

const agentNames = {codex:'Codex',claude:'Claude Code',opencode:'OpenCode'};
let configRevision = null, configRequest = 0, loadedConfigAgent = null, fileRequest = 0, openFileState = null, previewURL = null;
let fileDirectory = '', fileAction = null;
function selectFileDirectory(path) {
  fileDirectory=path;
  window.OceanChat?.selectDirectory(path).catch(e=>message(e.message));
}
function deleteEntryButton(project,path) {
  const button=document.createElement('button');button.className='delete-entry';button.type='button';button.textContent='×';button.title='Удалить '+path;button.setAttribute('aria-label','Удалить '+path);
  button.onclick=event=>{event.preventDefault();event.stopPropagation();showFileAction('delete',project,path);};return button;
}
async function loadAgentSettings() {
  const {data} = await api('/agent-settings');
  $('agent-configs').replaceChildren();
  for (const config of data.items) {
    const button=document.createElement('button');
    button.textContent=`${agentNames[config.agent_type]} · ${config.filename}`;
    button.onclick=()=>showAgentSettings(config.agent_type);
    $('agent-configs').append(button);
  }
  if (!$('agent-configs').children.length) $('agent-configs').textContent='Настройки агентов недоступны';
}
async function readAgentSettings() {
  const request=++configRequest, agent=$('config-agent').value;
  configRevision=null; loadedConfigAgent=null; $('save-agent-config').disabled=true;
  $('config-content').value=''; $('config-status').textContent='Загружаем…';
  try {
    const {data}=await api('/agent-settings/'+agent);
    if(request!==configRequest) return;
    configRevision=data.revision; loadedConfigAgent=agent;
    $('config-filename').textContent=`${agentNames[agent]} · ${data.filename}`;
    $('config-content').value=!data.configured&&window.OceanChat?.pendingAdvanced===agent?buildAgentConfig(agent,'MODEL_ID','https://api.example.com/v1','YOUR_API_KEY'):data.content; $('save-agent-config').disabled=false;
    $('config-status').textContent=data.configured?'Сохранённая конфигурация':'Новый файл настроек';
  } catch(error) { if(request===configRequest) $('config-status').textContent=error.message; }
}
function showAgentSettings(agent) {
  $('config-agent').value=agent; $('config-model').value=''; $('config-url').value=''; $('config-key').value='';
  $('config-builder').open=false;
  if(!$('agent-dialog').open) $('agent-dialog').showModal();
  readAgentSettings();
}
$('config-agent').onchange=()=>{ $('config-model').value=''; $('config-url').value=''; $('config-key').value=''; readAgentSettings(); };
$('configure-agent').onclick=()=>showAgentSettings($('agent').value);
$('close-agent-config').onclick=()=>{ $('config-key').value=''; $('agent-dialog').close(); };
$('agent-dialog').addEventListener('close',()=>{configRequest++; loadedConfigAgent=null; $('config-key').value=''; $('config-content').value='';});
function buildAgentConfig(agent,model,base,key) {
  if(base && !['https:','http:'].includes(new URL(base).protocol)) throw new Error('Укажите полный адрес HTTP или HTTPS');
  if(agent==='codex') {
    const lines=[]; if(model)lines.push('model = '+JSON.stringify(model));
    if(base||key) {lines.push('model_provider = "ocean"','','[model_providers.ocean]','name = "Ocean"',
      'base_url = '+JSON.stringify(base||'https://api.openai.com/v1'),'wire_api = "responses"');
      if(key)lines.push('http_headers = { Authorization = '+JSON.stringify('Bearer '+key)+' }');}
    return lines.length?lines.join('\n')+'\n':'# Настройки Codex\n';
  }
  const config={};
  if(agent==='claude') {
    if(model)config.model=model;
    if(base||key){config.env={};if(base)config.env.ANTHROPIC_BASE_URL=base;if(key)config.env.ANTHROPIC_API_KEY=key;}
  } else if(base) {
    if(!model)throw new Error('Для своего адреса OpenCode укажите ID модели');
    config.model='ocean/'+model;config.provider={ocean:{npm:'@ai-sdk/openai-compatible',name:'Ocean',options:{baseURL:base,...(key?{apiKey:key}:{})},models:{[model]:{name:model}}}};
  } else {
    if(model)config.model=model;
    if(key){const provider=model.split('/')[0];if(!provider||!model.includes('/'))throw new Error('Укажите модель OpenCode в формате провайдер/модель');config.provider={[provider]:{options:{apiKey:key}}};}
  }
  return JSON.stringify(config,null,2)+'\n';
}
$('generate-config').onclick=()=>{
  if(loadedConfigAgent!==$('config-agent').value)return;
  try {$('config-content').value=buildAgentConfig($('config-agent').value,$('config-model').value.trim(),$('config-url').value.trim(),$('config-key').value);
    $('config-key').value='';$('config-status').textContent='Конфиг сформирован. Проверьте текст и сохраните.';
  } catch(error) {$('config-status').textContent=error.message;}
};
$('agent-config-form').onsubmit=async event=>{
  event.preventDefault(); const agent=loadedConfigAgent; if(!agent || agent!==$('config-agent').value)return;
  $('save-agent-config').disabled=true;
  try {
    const {data}=await api('/agent-settings/'+agent,{method:'PUT',body:JSON.stringify({content:$('config-content').value,expected_revision:configRevision})});
    configRevision=data.revision;
    $('config-status').textContent='Сохранено. Настройки применятся в новой сессии.';
    await loadAgentSettings();
    document.dispatchEvent(new CustomEvent('agent-config-saved',{detail:{agent}}));
  } catch(error) { $('config-status').textContent=error.message; }
  finally { if(loadedConfigAgent===agent)$('save-agent-config').disabled=false; }
};
async function loadFiles() {
  const request=++fileRequest, project=$('project').value;
  $('files').replaceChildren(); if(!project)return;
  {const row=document.createElement('div'),root=document.createElement('button');row.className='directory-root-line';row.dataset.directory='';root.className='file-entry project-root';root.textContent='⌂ '+($('project').selectedOptions[0]?.textContent||'Корень проекта');root.onclick=()=>selectFileDirectory('');row.append(root);$('files').append(row);}
  const fill=async(path,parent)=>{
    const {data}=await api(`/projects/${project}/files?path=${encodeURIComponent(path)}`);
    if(request!==fileRequest)return;
    for(const name of data.entries.slice(0,500)) {
      const relative=path?path+'/'+name:name;
      const item=document.createElement('div'); parent.append(item);
      try {
        const {data:stat}=await api(`/projects/${project}/files/stat?include_revision=false&path=${encodeURIComponent(relative)}`);
        if(request!==fileRequest)return;
        if(stat.type==='directory') {
          const details=document.createElement('details'), summary=document.createElement('summary'), children=document.createElement('div');
          summary.textContent=name; summary.dataset.directory=relative; summary.onclick=()=>selectFileDirectory(relative);summary.append(deleteEntryButton(project,relative)); details.append(summary,children); item.append(details);
          let loaded=false;
          details.ontoggle=()=>{if(details.open&&!loaded){loaded=true;fill(relative,children).catch(e=>{loaded=false;children.textContent=e.message;});}};
          if(window.OceanChat&&(window.OceanChat.directory===relative||window.OceanChat.directory.startsWith(relative+'/')))details.open=true;
        } else {
          const button=document.createElement('button'); button.className='file-entry'; button.textContent=name;
          item.className='file-line';button.onclick=()=>{selectFileDirectory(path);openFile(project,relative);}; item.append(button,deleteEntryButton(project,relative));
        }
      } catch(error) { item.textContent=name+' · '+error.message; }
    }
    if(!data.entries.length&&path==='')parent.append(document.createTextNode('Проект пока пуст'));
    window.OceanChat?.updateDirectory();
    if(data.entries.length>500)parent.append(document.createTextNode('Показаны первые 500 элементов'));
  };
  try { await fill('', $('files')); } catch(error) { if(request===fileRequest)$('files').textContent=error.message; }
}
function closeFile() {
  openFileState=null; $('file-editor').hidden=true; $('workbench').classList.remove('editor-open');
  if(previewURL){URL.revokeObjectURL(previewURL);previewURL=null;}
}
async function openFile(project,path) {
  closeFile(); const state={project,path,revision:null};openFileState=state;
  $('file-title').textContent=path; $('file-status').textContent='Загружаем…'; $('file-content').value=''; $('file-content').hidden=false;
  $('file-preview').hidden=true; $('save-file').disabled=true; $('file-editor').hidden=false; $('workbench').classList.add('editor-open');
  try {
    const {data}=await api(`/projects/${project}/files/content?path=${encodeURIComponent(path)}`);
    if(openFileState!==state)return;
    state.revision=data.revision;
    const bytes=Uint8Array.from(atob(data.content),c=>c.charCodeAt(0));
    const extension=path.split('.').at(-1).toLowerCase(), mime={png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',webp:'image/webp',gif:'image/gif'}[extension];
    if(mime) {previewURL=URL.createObjectURL(new Blob([bytes],{type:mime}));$('file-preview').src=previewURL;$('file-preview').hidden=false;$('file-content').hidden=true;}
    else {if(bytes.includes(0))throw new Error('Двоичный файл');$('file-content').value=new TextDecoder('utf-8',{fatal:true}).decode(bytes);$('save-file').disabled=false;}
    $('file-status').textContent=mime?'Просмотр изображения':'Изменения сохраняются через API проекта';
  } catch(error) { if(openFileState===state)$('file-status').textContent=error.message; }
}
$('save-file').onclick=async()=>{
  const state=openFileState;if(!state)return;$('save-file').disabled=true;
  try {
    const bytes=new TextEncoder().encode($('file-content').value);let content='';
    for(let i=0;i<bytes.length;i+=8192)content+=String.fromCharCode(...bytes.subarray(i,i+8192));
    const result=await waitOperation(await api(`/projects/${state.project}/files/content?path=${encodeURIComponent(state.path)}`,{method:'PUT',body:JSON.stringify({content:btoa(content),expected_revision:state.revision})}));
    state.revision=result.revision;
    if(openFileState===state)$('file-status').textContent='Файл сохранён';
  } catch(error) {if(openFileState===state)$('file-status').textContent=error.message==='DirectoryLocked'?'Каталог занят агентом. Сохраните файл после завершения сессии.':error.message;}
  finally {if(openFileState===state)$('save-file').disabled=false;}
};
$('close-file').onclick=closeFile;
$('refresh-files').onclick=loadFiles;

async function showFileAction(kind,project=$('project').value,path=window.OceanChat?.directory??fileDirectory) {
  if(!project||fileAction?.busy)return;
  const action={kind,project,path,plan:[],busy:false};fileAction=action;
  $('file-action-title').textContent=kind==='delete'?'Удалить':'Создать '+(kind==='file'?'файл':'папку');
  $('file-name-label').hidden=kind==='delete';$('file-action-name').required=kind!=='delete';$('file-action-name').value='';
  $('file-action-description').textContent=kind==='delete'?path:'В папке: '+(path||'Корень проекта');
  $('file-action-submit').textContent=kind==='delete'?'Удалить':'Создать';$('file-action-status').textContent='';$('file-action-submit').disabled=kind==='delete';
  if(!$('file-action-dialog').open)$('file-action-dialog').showModal();
  if(kind!=='delete'){$('file-action-name').focus();return;}
  try {
    if(!path)throw new Error('Корень проекта удалить нельзя');
    let count=0;
    const collect=async target=>{
      if(++count>1000)throw new Error('Слишком много элементов. Удаляйте содержимое частями.');
      const {data:stat}=await api(`/projects/${project}/files/stat?path=${encodeURIComponent(target)}`);
      if(stat.type==='directory'){
        const {data}=await api(`/projects/${project}/files?path=${encodeURIComponent(target)}`);
        for(const name of data.entries)await collect(target+'/'+name);
      }
      const revision=target===openFileState?.path&&project===openFileState?.project&&openFileState.revision?openFileState.revision:stat.revision;
      action.plan.push({path:target,revision});
    };
    await collect(path);if(fileAction!==action)return;
    $('file-action-description').textContent=`Удалить «${path}»${action.plan.length>1?' со всем содержимым ('+action.plan.length+' элементов)':''}?`;
    $('file-action-status').textContent='Это действие нельзя отменить в интерфейсе.';$('file-action-submit').disabled=false;
  }catch(error){if(fileAction===action)$('file-action-status').textContent=error.message;}
}
$('new-file').onclick=()=>showFileAction('file');$('new-directory').onclick=()=>showFileAction('directory');
$('delete-file').onclick=()=>{if(openFileState)showFileAction('delete',openFileState.project,openFileState.path);};
$('file-action-close').onclick=()=>{if(!fileAction?.busy)$('file-action-dialog').close();};
$('file-action-dialog').addEventListener('cancel',event=>{if(fileAction?.busy)event.preventDefault();});
$('file-action-dialog').addEventListener('close',()=>{fileAction=null;});
$('file-action-form').onsubmit=async event=>{
  event.preventDefault();const action=fileAction;if(!action||action.busy||$('file-action-submit').disabled)return;
  let path=action.path,removed=0;
  try{
    if(action.kind!=='delete'){
      const name=$('file-action-name').value.trim();
      if(!name||['.','..','.agents','.zfs'].includes(name)||/[\\/\x00-\x1f\x7f]/.test(name))throw new Error('Укажите имя без слешей и служебных символов');
      path=path?path+'/'+name:name;
    }
    action.busy=true;$('file-action-submit').disabled=true;$('file-action-close').disabled=true;
    $('file-action-status').textContent=action.kind==='delete'?'Удаляем…':'Создаём…';
    if(action.kind==='delete'){
      for(const item of action.plan){
        await waitOperation(await api(`/projects/${action.project}/files?path=${encodeURIComponent(item.path)}${item.revision?'&expected_revision='+encodeURIComponent(item.revision):''}`,{method:'DELETE'}));removed++;
        if(openFileState?.project===action.project&&openFileState.path===item.path)closeFile();
      }
      if(action.project===$('project').value){const directory=window.OceanChat?.directory??fileDirectory;if(directory===path||directory.startsWith(path+'/'))selectFileDirectory(path.split('/').slice(0,-1).join('/'));}
    }else if(action.kind==='directory')await waitOperation(await api(`/projects/${action.project}/directories`,{method:'POST',body:JSON.stringify({path})}));
    else await waitOperation(await api(`/projects/${action.project}/files/content?path=${encodeURIComponent(path)}`,{method:'PUT',body:JSON.stringify({content:'',expected_revision:null})}));
    $('file-action-dialog').close();
    if(action.project===$('project').value){await loadFiles();if(action.kind==='file')await openFile(action.project,path);}
    message(action.kind==='delete'?'Удалено':action.kind==='file'?'Файл создан':'Папка создана');
  }catch(error){
    $('file-action-status').textContent=(error.message==='DirectoryLocked'?'Папка занята активной сессией. Завершите её перед изменением файлов.':error.message)+(removed?` Уже удалено: ${removed}. Обновите дерево перед повторной попыткой.`:'');
    if(removed){action.plan=[];loadFiles().catch(()=>{});}else $('file-action-submit').disabled=false;
  }finally{action.busy=false;$('file-action-close').disabled=false;}
};
