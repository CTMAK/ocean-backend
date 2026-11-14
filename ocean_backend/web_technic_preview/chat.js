'use strict';
(() => {
if(document.body.dataset.mode!=='chat')return;
const icons={codex:'openai',claude:'claude',opencode:'opencode'};
const make=(tag,cls,text)=>{const element=document.createElement(tag);if(cls)element.className=cls;if(text!==undefined)element.textContent=text;return element;};
const icon=agent=>{const img=make('img');img.src='/terminal/assets/brand-'+icons[agent]+'.svg';img.alt=agentNames[agent];return img;};
function inline(parent,text){
 const pattern=/(https?:\/\/[^\s<>]+|`[^`\n]+`|\*\*[^*\n]+\*\*)/g;let start=0;
 for(const match of text.matchAll(pattern)){
  parent.append(document.createTextNode(text.slice(start,match.index)));const value=match[0];
  if(value.startsWith('http')){const a=make('a',null,value);a.href=value;a.target='_blank';a.rel='noopener noreferrer';parent.append(a);}
  else if(value.startsWith('`'))parent.append(make('code',null,value.slice(1,-1)));
  else parent.append(make('strong',null,value.slice(2,-2)));
  start=match.index+value.length;
 }
 parent.append(document.createTextNode(text.slice(start)));
}
function markdown(element,text){
 element.replaceChildren();const sections=text.split(/```/);
 sections.forEach((part,index)=>{
  if(index%2){const newline=part.indexOf('\n');const language=newline>=0?part.slice(0,newline).trim():'';const code=newline>=0?part.slice(newline+1):part;
   const heading=make('div','code-heading');heading.append(make('span',null,language));const copy=make('button',null,'Копировать');copy.type='button';copy.onclick=()=>navigator.clipboard.writeText(code).then(()=>{copy.textContent='Скопировано';}).catch(()=>{copy.textContent='Выделите текст';});heading.append(copy);
   const pre=make('pre');pre.append(make('code',null,code));element.append(heading,pre);return;}
  for(const paragraph of part.split(/\n\s*\n/)){
   if(!paragraph)continue;const heading=/^(#{1,4})\s+([^\n]+)$/.exec(paragraph);const node=make(heading?'h'+Math.min(4,heading[1].length+1):'p');
   inline(node,heading?heading[2]:paragraph.replace(/^[-*]\s+/gm,'• '));element.append(node);
  }
 });
}
const Chat={
 directory:'',directorySessions:[],projectSessions:[],sessionsProject:null,sessionsObservedAt:0,connections:new Map(),items:new Map(),turnElements:new Map(),questionCards:new Map(),modelCatalog:new Map(),turnModels:new Map(),modelChoice:'',actualModel:null,modelsReady:false,attachmentURLs:[],draft:[],cursor:0,generation:0,historyRequest:0,session:null,ws:null,timer:null,ping:null,ready:false,busy:false,launching:false,activeTurn:null,pendingSend:null,
 async refreshConnections(){const {data}=await api('/agent-connections');this.connections=new Map(data.items.map(v=>[v.agent_type,v]));},
 updateDirectory(){
  $('selected-directory').textContent=this.directory||'Корень проекта';$('history-directory').textContent=this.directory||'Корень проекта';
  for(const node of document.querySelectorAll('[data-directory]'))node.classList.toggle('directory-selected',node.dataset.directory===this.directory);
  this.renderDirectorySessions();
 },
 renderDirectorySessions(){
  const active=this.sessionsProject===$('project').value&&Date.now()-this.sessionsObservedAt<30000
   ?this.projectSessions.filter(s=>s.status==='Running'&&['chat-v1','terminal-v1'].includes(s.harness_version)):[];
  const byDirectory=new Map();
  for(const session of active){const list=byDirectory.get(session.scope)||[];list.push(session);byDirectory.set(session.scope,list);}
  for(const node of document.querySelectorAll('#files [data-directory]')){
   for(const badge of node.querySelectorAll('.directory-agent-badge'))badge.remove();
   for(const session of byDirectory.get(node.dataset.directory)||[]){
    const label=`Активная сессия · ${agentNames[session.agent_type]||session.agent_type} · ${session.title}`;
    const badge=make('span','directory-agent-badge');badge.dataset.agent=session.agent_type;badge.dataset.session=session.id;
    badge.title=label;badge.setAttribute('aria-label',label);badge.setAttribute('role','button');badge.tabIndex=0;
    const dot=make('span','session-running-dot');dot.setAttribute('aria-hidden','true');badge.append(icon(session.agent_type),dot);
    badge.onclick=event=>{event.preventDefault();event.stopPropagation();connectTerminal(session);};
    badge.onkeydown=event=>{if(event.key==='Enter'||event.key===' '){event.preventDefault();event.stopPropagation();badge.click();}};
    node.append(badge);
   }
  }
 },
 async selectDirectory(path){
  if(path===this.directory){this.updateDirectory();return;}
  this.directory=path;this.updateDirectory();this.disconnect();selected=null;this.session=null;this.clear();
  await this.loadHistory();const remembered=sessionStorage.getItem(this.memoryKey());
  const target=this.directorySessions.find(s=>s.id===remembered)||this.directorySessions.find(s=>s.harness_version==='chat-v1'&&s.status==='Running');
  if(target)connectTerminal(target);
 },
 memoryKey(){return 'ocean-chat/'+$('project').value+'/'+this.directory;},
 projectChanged(){this.directory='';this.projectSessions=[];this.sessionsProject=null;this.updateDirectory();this.disconnect();this.session=null;this.clear();},
 async loadHistory(){
  const request=++this.historyRequest,project=$('project').value,directory=this.directory;
  if(!project){$('directory-sessions').replaceChildren();return;}
  const sessions=[];let cursor=null;
  do{const {data}=await api(`/projects/${project}/sessions?limit=100${cursor?'&cursor='+cursor:''}`);if(request!==this.historyRequest)return;sessions.push(...data.items);cursor=data.next_cursor;}while(cursor);
  if(request!==this.historyRequest||project!==$('project').value||directory!==this.directory)return;
  this.projectSessions=sessions;this.sessionsProject=project;this.sessionsObservedAt=Date.now();this.renderDirectorySessions();
  sessions.sort((a,b)=>b.created_at.localeCompare(a.created_at));this.directorySessions=sessions.filter(s=>s.scope===directory&&['chat-v1','terminal-v1'].includes(s.harness_version));
  $('directory-sessions').replaceChildren();
  for(const session of this.directorySessions){
   const button=make('button','history-entry');button.dataset.session=session.id;button.setAttribute('aria-current',String(selected?.id===session.id));button.append(icon(session.agent_type));
   const labels=make('span');labels.append(make('strong',null,session.title));
   const status={Running:'работает',Stopped:'завершена',Exited:'агент завершился',Launching:'запускается',RecoveryRequired:'требует проверки',Failed:'ошибка'}[session.status]||session.status;
   labels.append(make('small',null,`${agentNames[session.agent_type]||session.agent_type} · ${status}`));
   labels.append(make('small',null,new Date(session.created_at).toLocaleString('ru-RU',{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'})));
   if(session.harness_version==='terminal-v1')labels.append(make('small',null,'Технический терминал'));
   button.append(labels);button.disabled=!['Running','Stopped','Exited','RecoveryRequired'].includes(session.status)||(session.harness_version==='terminal-v1'&&!['Running','Exited','RecoveryRequired'].includes(session.status));
   button.onclick=()=>{if(session.harness_version==='chat-v1')this.openSession(session);else connectTerminal(session);};$('directory-sessions').append(button);
  }
  if(!this.directorySessions.length)$('directory-sessions').append(make('p','hint','В этой папке ещё нет сессий'));
 },
 async openSession(session){
  if(session.status!=='Stopped')return this.attach(session);
  if(this.launching)return;
  this.launching=true;
  try{
   await this.attach(session);$('chat-state').textContent='Возобновляем сессию…';this.updateButtons();
   const {data:current}=await api('/sessions/'+session.id);
   if(current.status==='Stopped')await waitOperation(await api('/sessions/'+session.id+'/resume',{method:'POST'}));
   else if(current.status!=='Running')throw new Error('Сессия уже запускается. Обновите историю через несколько секунд.');
   const {data}=await api('/sessions/'+session.id);await this.attach(data);
  }catch(error){this.error('Не удалось возобновить сессию: '+error.message);}
  finally{this.launching=false;this.updateButtons();}
 },
 async startAgent(agent,{force=false}={}){
  if(this.launching)return;if(!$('project').value){message('Сначала выберите проект');return;}
  this.launching=true;this.updateButtons();
  try{
   await this.loadHistory();await this.refreshConnections();
   const existing=this.directorySessions.find(s=>s.agent_type===agent&&s.harness_version==='chat-v1'&&s.status==='Running');
   if(existing&&!force){await this.attach(existing);return existing;}
   if(existing&&force){
    const hasMessages=Array.from(this.items.keys()).some(key=>key.startsWith('user:'));
    if(this.session?.id===existing.id&&!hasMessages){await waitOperation(await api('/sessions/'+existing.id+'/stop',{method:'POST'}));this.disconnect();this.session.status='Stopped';}
    else {await this.attach(existing);message('Настройки сохранены и применятся к новой сессии. Текущая беседа продолжает работать.');return existing;}
   }
   const connection=this.connections.get(agent);
   if(!force&&!connection?.connected&&!connection?.configured){this.showConnect(agent);return;}
   const occupied=this.directorySessions.find(s=>s.status==='Running'&&s.id!==existing?.id);
   if(occupied)throw new Error('В этой папке уже работает '+(agentNames[occupied.agent_type]||'агент')+'. Откройте его сессию или выберите другую папку.');
   return await this.launch(agent);
  }catch(error){message(error.message);if($('connect-agent').open)$('connect-status').textContent=error.message;}
  finally{this.launching=false;this.updateButtons();}
 },
 async launch(agent){
  const project=$('project').value,path=this.directory;
  const title=Array.from(`${agentNames[agent]} · ${path.split('/').at(-1)||$('project').selectedOptions[0]?.textContent||'Проект'}`).slice(0,200).join('');
  message('Запускаем '+agentNames[agent]+'…');
  const operation=await api(`/projects/${project}/sessions`,{method:'POST',body:JSON.stringify({path,title,agent_type:agent,interface:'chat'})});
  const result=await waitOperation(operation);const {data}=await api('/sessions/'+result.session_id);
  if(project===$('project').value&&path===this.directory){await this.attach(data);await this.loadHistory();}
  return data;
 },
 showConnect(agent){
  this.setupAgent=agent;$('connect-title').textContent='Подключить '+agentNames[agent];
  $('connect-description').textContent=agent==='claude'?'Войдите в аккаунт Claude в браузере и вставьте полученный код сюда. Вход сохранится для следующих сессий.':'Войдите через ChatGPT по ссылке и коду подтверждения. Вход сохранится для следующих сессий.';
  $('connect-method-label').hidden=false;$('connect-method').value='device';$('connect-method').options[0].textContent=agent==='claude'?'Войти через аккаунт Claude':'Войти через ChatGPT';
  $('connect-api-fields').hidden=true;$('connect-model').value='';$('connect-url').value='';$('connect-key').value='';
  $('connect-url').placeholder=agent==='claude'?'https://api.anthropic.com':'https://api.example.com/v1';
  $('connect-model').placeholder=agent==='opencode'?'ID модели, например Qwen3.5-9B':'ID модели';
  $('connect-submit').textContent=agent==='claude'?'Войти через аккаунт Claude':'Войти через ChatGPT';$('connect-submit').disabled=false;
  $('connect-device').hidden=true;$('connect-code-form').hidden=true;$('connect-auth-code').value='';$('connect-code-submit').disabled=false;$('connect-status').textContent='';
  if(!$('connect-agent').open)$('connect-agent').showModal();
 },
 disconnect(){this.generation++;clearTimeout(this.timer);clearInterval(this.ping);if(this.ws){this.ws.onclose=null;this.ws.close();this.ws=null;}},
 clear(){
  this.items.clear();this.turnElements.clear();this.cursor=0;this.ready=false;this.busy=false;this.activeTurn=null;this.pendingSend=null;this.lastErrorCode=null;
  this.questionCards.clear();this.modelCatalog.clear();this.turnModels.clear();this.modelsReady=false;this.actualModel=null;
  this.modelChoice=this.session?sessionStorage.getItem('ocean-chat-model/'+this.session.id)||'':'';this.renderModels();
  for(const url of this.attachmentURLs)URL.revokeObjectURL(url);this.attachmentURLs=[];this.draft=[];$('chat-attachments').replaceChildren();
  $('chat-feed').replaceChildren();const empty=make('div');empty.id='chat-empty';empty.append(make('div','empty-symbol','✦'),make('h2',null,'С чем поработаем?'),make('p',null,'Выберите папку слева и нажмите агента.'));$('chat-feed').append(empty);
  $('chat-title').textContent='Начните разговор';$('chat-agent').textContent='Ocean';$('chat-state').textContent='';$('chat-input').value='';$('chat-error').hidden=true;this.updateButtons();
 },
 async attach(session,reset=true){
  detach();selected=session;this.session=session;this.directory=session.scope;this.updateDirectory();
  $('terminal-panel').hidden=true;$('chat-panel').hidden=false;
  if(reset)this.clear();
  $('chat-title').textContent=session.title;$('chat-agent').textContent=agentNames[session.agent_type];$('chat-state').textContent=session.status==='Running'?'Подключаемся…':'История сессии';
  $('chat-config').hidden=false;$('chat-end').hidden=session.status!=='Running';$('chat-account').hidden=session.status!=='Running';
  $('stop').disabled=!['Running','Exited','RecoveryRequired'].includes(session.status);
  sessionStorage.setItem(this.memoryKey(),session.id);
  for(const button of document.querySelectorAll('.agent-launch'))button.setAttribute('aria-pressed',String(button.dataset.agent===session.agent_type));
  const generation=this.generation;const ws=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/api/v1/sessions/${session.id}/chat`);this.ws=ws;
  ws.onopen=()=>{ws.send(JSON.stringify({type:'auth',token,after:this.cursor}));this.ping=setInterval(()=>{if(ws.readyState===WebSocket.OPEN)ws.send(JSON.stringify({type:'ping'}));},15000);};
  ws.onmessage=event=>{
   if(generation!==this.generation)return;const data=JSON.parse(event.data);
   if(data.type==='attached'){message(this.session.status==='Stopped'?'Открыта сохранённая история сессии.':'Чат подключён. Можно закрыть вкладку и вернуться к этой сессии.');}
   if(data.type==='event'){if(data.event.sequence<=this.cursor)return;this.apply(data.event);this.cursor=data.event.sequence;}
   if(data.type==='state'){
    this.session.status=data.status;selected.status=data.status;this.activeTurn=data.turns[0]?.id||null;this.busy=data.turns.length>0;this.nativeAlive=data.alive&&data.agent_connected;
    $('chat-state').textContent=data.status!=='Running'?'История сессии':!data.alive?'Агент завершился':!data.agent_connected?'Нет связи с агентом':this.busy?'Агент работает…':this.ready?'Готов к сообщению':'Агент запускается…';this.updateButtons();
   }
   if(data.type==='error'){this.error('Чат: '+data.code);if(['Unauthenticated','NotFound','UseTechnicalTerminal'].includes(data.code))this.noReconnect=true;}
  };
  this.noReconnect=false;
  ws.onclose=()=>{clearInterval(this.ping);if(generation!==this.generation)return;this.nativeAlive=false;this.updateButtons();if(this.session?.status==='Running'&&!this.noReconnect){$('chat-state').textContent='Восстанавливаем соединение…';this.timer=setTimeout(()=>this.attach(session,false),2000);}};
  this.updateButtons();this.loadHistory().catch(e=>message(e.message));
 },
 updateButtons(){
  const live=this.session?.harness_version==='chat-v1'&&this.session.status==='Running'&&this.ready&&this.nativeAlive&&!this.authPending;
  $('chat-input').disabled=!live;$('chat-send').disabled=!live||this.busy||this.sending;$('chat-attach').disabled=!live||this.busy;
  $('chat-cancel').hidden=!this.busy||!live;$('chat-end').hidden=!['Running','Exited','RecoveryRequired'].includes(this.session?.status);
  $('chat-model').disabled=!live||!this.modelsReady;
  for(const button of document.querySelectorAll('.agent-launch'))button.disabled=this.launching;
 },
 renderModels(){
  const select=$('chat-model');select.replaceChildren();const current=make('option',null,this.modelsReady?'Текущая модель агента':'Получаем модели…');current.value='';select.append(current);
  for(const model of this.modelCatalog.values()){const option=make('option',null,model.name||model.id);option.value=model.id;select.append(option);}
  if(this.modelsReady&&this.modelChoice&&!this.modelCatalog.has(this.modelChoice))this.modelChoice='';
  select.value=this.modelChoice;this.updateButtons();
 },
 setModel(event){
  const model=event.data.model||event.data.id;if(!model)return;
  this.actualModel=model;$('chat-agent').textContent=agentNames[this.session.agent_type]+' · '+model;
  const id=event.data.id||model;if(!this.modelCatalog.has(id))this.modelCatalog.set(id,{id,name:model,resolved:model});
  if(event.turn_id){this.turnModels.set(event.turn_id,model);for(const item of this.items.values())if(item.author&&item.turn===event.turn_id&&!item.element.classList.contains('user'))item.author.textContent=agentNames[this.session.agent_type]+' · '+model;}
  this.renderModels();
 },
 error(text){$('chat-error').textContent=text;$('chat-error').hidden=false;},
 scroll(){const feed=$('chat-feed');if(feed.scrollHeight-feed.scrollTop-feed.clientHeight<250)feed.scrollTop=feed.scrollHeight;},
 messageItem(event){
  const key=(event.kind==='user'?'user:':'assistant:')+(event.turn_id||'')+':'+(event.item_id||event.turn_id);let item=this.items.get(key);
  if(item)return item;$('chat-empty')?.remove();
  const row=make('div','chat-message '+(event.kind==='user'?'user':'assistant')),avatar=make('div','chat-avatar');
  if(event.kind==='user')avatar.textContent='Вы';else avatar.append(icon(this.session.agent_type));
  const main=make('div','message-main'),body=make('div','message-body'),author=make('div','message-author',event.kind==='user'?'Вы':agentNames[this.session.agent_type]);main.append(author,body);row.append(avatar,main);$('chat-feed').append(row);
  if(event.kind!=='user'&&this.turnModels.has(event.turn_id))author.textContent+=' · '+this.turnModels.get(event.turn_id);
  item={element:row,body,main,author,text:'',turn:event.turn_id};this.items.set(key,item);
  if(event.kind==='user'){const status=make('div','turn-status','Отправлено');main.append(status);this.turnElements.set(event.turn_id,status);}
  return item;
 },
 apply(event){
  const feed=$('chat-feed'),atBottom=feed.scrollHeight-feed.scrollTop-feed.clientHeight<180;
  if(event.kind==='user'){
   const item=this.messageItem(event);item.text=event.text;markdown(item.body,event.text);
   for(const attachment of event.data.attachments||[])if(!item.attachmentsAdded)this.attachment(item.main,attachment);
   item.attachmentsAdded=true;
   if(this.pendingSend?.id===event.turn_id){this.pendingSend=null;$('chat-input').value='';this.draft=[];this.renderDraft();}
  }else if(event.kind==='delta'||event.kind==='message'){
   const item=this.messageItem(event);item.text=event.kind==='delta'?item.text+event.text:event.text;
   if(!item.scheduled){item.scheduled=true;requestAnimationFrame(()=>{item.scheduled=false;markdown(item.body,item.text);if(atBottom)feed.scrollTop=feed.scrollHeight;});}
  }else if(event.kind==='tool'||event.kind==='tool_delta'){
   $('chat-empty')?.remove();const key='tool:'+(event.turn_id||'')+':'+event.item_id;let item=this.items.get(key);
   if(!item){const element=make('details','chat-tool'),title=make('summary',null,'Действие агента'),output=make('pre');element.append(title,output);feed.append(element);item={element,title,output,text:''};this.items.set(key,item);}
   if(event.kind==='tool_delta')item.text+=event.text;else if(event.text)item.text=event.text;
   item.output.textContent=item.text;if(event.data.title||event.data.name)item.title.textContent=event.data.title||event.data.name;
   if(event.data.status)item.element.dataset.status=event.data.status;
  }else if(event.kind==='turn_started'){this.busy=true;this.activeTurn=event.turn_id;this.turnElements.get(event.turn_id)?.replaceChildren(document.createTextNode('Агент работает…'));}
  else if(event.kind==='turn_completed'){
   this.busy=false;this.activeTurn=null;const state={completed:'Ответ завершён',cancelled:'Ответ остановлен',failed:'Ошибка ответа'}[event.data.status]||'Ответ завершён';
   this.turnElements.get(event.turn_id)?.replaceChildren(document.createTextNode(state));
   for(const [id,question] of this.questionCards)if(question.turn===event.turn_id&&!question.answered)this.closeQuestion(id);
   this.loadHistory().catch(()=>{});loadFiles().catch(()=>{});
  }else if(event.kind==='ready'){if(!this.session.epoch||this.session.epoch<=1||event.data.epoch===this.session.epoch){this.ready=true;this.nativeAlive=true;if(this.lastErrorCode==='AgentExited'){$('chat-error').hidden=true;this.lastErrorCode=null;}}if(event.data.model)this.setModel(event);}
  else if(event.kind==='models'){
   this.modelCatalog=new Map((event.data.items||[]).filter(m=>typeof m.id==='string'&&m.id.length<=512).map(m=>[m.id,m]));this.modelsReady=true;
   if(event.data.current&&!this.actualModel)this.actualModel=event.data.current;
   this.renderModels();if(this.actualModel)$('chat-agent').textContent=agentNames[this.session.agent_type]+' · '+this.actualModel;
  }else if(event.kind==='model')this.setModel(event);
  else if(event.kind==='error'||event.kind==='delivery_error'){if(event.data.code!=='AgentExited'||this.session.status!=='Stopped'){this.lastErrorCode=event.data.code;this.error(event.text||event.data.code||'Ошибка агента');}if(event.turn_id)this.turnElements.get(event.turn_id)?.replaceChildren(document.createTextNode(event.kind==='delivery_error'?'Доставка не подтверждена':'Ошибка ответа'));}
  else if(event.kind==='auth')this.auth(event.data);
  else if(event.kind==='question')this.question(event);
  else if(event.kind==='question_answered')this.closeQuestion(event.data.request_id,event.data.answers);
  else if(event.kind==='question_closed')this.closeQuestion(event.data.request_id);
  else if(event.kind==='activity'&&event.text){const notice=make('div','chat-notice',event.text);feed.append(notice);}
  this.updateButtons();if(atBottom)feed.scrollTop=feed.scrollHeight;
 },
 auth(data){
  if(data.pending!==undefined){this.authPending=!!data.pending;this.updateButtons();}
  if(data.logged_in){
   this.authPending=false;$('chat-error').hidden=true;this.connections.set(this.session.agent_type,{connected:true,configured:true});$('chat-account').textContent='Аккаунт подключён';
   if(this.authRequested&&$('connect-agent').open&&this.setupAgent===this.session.agent_type){this.authRequested=false;$('connect-status').textContent='Вход выполнен';$('connect-auth-code').value='';setTimeout(()=>{$('connect-agent').close();$('chat-input').focus();},500);}
  }else if(data.url&&this.authRequested&&$('connect-agent').open){
   let url;try{url=new URL(data.url);}catch{return;}if(url.protocol!=='https:')return;
   $('connect-device').hidden=false;$('connect-link').href=url.href;$('connect-link').textContent=url.host+url.pathname;$('connect-code').textContent=data.user_code||'';$('connect-status').textContent='Ожидаем завершения входа…';
   $('connect-instructions').textContent=data.requires_code?'Откройте страницу входа. После подтверждения скопируйте код в поле ниже.':(data.instructions||'Откройте страницу входа и введите код:');
   $('connect-code-form').hidden=!data.requires_code;
  }else if(data.error){this.authPending=false;this.authRequested=false;$('connect-status').textContent=data.error;$('connect-submit').disabled=false;$('connect-code-submit').disabled=false;}
 },
 question(event){
  const id=event.data.request_id;if(!id||this.questionCards.has(id))return;
  const card=make('form','question-card'),fields=[],status=make('p','question-status');card.dataset.request=id;card.append(make('strong',null,'Вопрос агента'));
  const entry={card,fields,status,turn:event.turn_id,clientId:crypto.randomUUID(),answered:false};this.questionCards.set(id,entry);
  const answers=()=>Object.fromEntries(fields.map(field=>[field.id,field.free?[field.free.value.trim()]:field.choices.filter(c=>c.input.checked).map(c=>c.custom?c.custom.value.trim():c.value)]));
  const update=()=>{send.disabled=!fields.length||Object.values(answers()).some(values=>!values.length||values.some(v=>!v));};
  for(const [index,q] of (event.data.questions||[]).slice(0,20).entries()){
   const group=make('fieldset'),legend=make('legend',null,q.question||q.header||'Уточнение');group.append(legend);
   const field={id:q.id||q.question||q.header||String(index),choices:[],secret:!!q.isSecret};fields.push(field);
   const options=(q.options||[]).slice(0,20),multiple=!!(q.multiSelect||q.multiple);
   if(multiple)group.append(make('p','hint','Можно выбрать несколько вариантов'));
   if(!options.length){field.free=make(q.isSecret?'input':'textarea');if(q.isSecret)field.free.type='password';field.free.placeholder='Ваш ответ';field.free.required=true;field.free.maxLength=4096;field.free.oninput=update;group.append(field.free);}
   else{
    const add=(label,description,custom=false)=>{
     const row=make('label','question-option'),input=make('input'),text=make('span');input.type=multiple?'checkbox':'radio';input.name='question-'+id+'-'+index;
     text.append(make('strong',null,label));if(description)text.append(make('small',null,description));row.append(input,text);group.append(row);
     const choice={input,value:label};field.choices.push(choice);
     if(custom){choice.custom=make(q.isSecret?'input':'textarea');if(q.isSecret)choice.custom.type='password';choice.custom.placeholder='Напишите свой вариант';choice.custom.maxLength=4096;choice.custom.hidden=true;choice.custom.oninput=update;group.append(choice.custom);}
     input.onchange=()=>{for(const item of field.choices)if(item.custom)item.custom.hidden=!item.input.checked;update();};
    };
    for(const option of options)add(option.label,option.description);
    if(q.isOther!==false&&q.custom!==false)add('Свой ответ','',true);
   }
   card.append(group);
  }
  const send=make('button',null,'Отправить ответ');send.disabled=true;card.append(status,send);entry.send=send;
  card.onsubmit=async e=>{e.preventDefault();if(send.disabled)return;send.disabled=true;const values=answers();status.textContent='Отправляем ответ…';
   try{await this.control('answer',{request_id:id,answers:values},entry.clientId);if(!entry.answered)status.textContent='Ответ отправлен. Ожидаем продолжения…';}
   catch(error){status.textContent=error.message;update();}
  };
  if(this.session.status!=='Running')this.closeQuestion(id);$('chat-feed').append(card);
 },
 closeQuestion(id,answers){
  const entry=this.questionCards.get(id);if(!entry||entry.answered)return;
  if(answers){entry.answered=true;entry.card.dataset.answered='true';
   for(const field of entry.fields){const values=answers[field.id]||[];
    if(field.free)field.free.value=values.join(', ');
    for(const choice of field.choices){if(choice.custom){const own=values.filter(v=>!field.choices.some(c=>!c.custom&&c.value===v));choice.input.checked=own.length>0;choice.custom.hidden=!own.length;choice.custom.value=own.join(', ');}else choice.input.checked=values.includes(choice.value);}
   }
   entry.status.textContent='Вы ответили: '+entry.fields.map(field=>field.secret?'[скрытый ответ]':(answers[field.id]||[]).join(', ')).join(' · ');
  }else entry.status.textContent='Вопрос закрыт';
  for(const input of entry.card.querySelectorAll('input,textarea,button'))input.disabled=true;
  entry.send.hidden=true;
 },
 async attachment(parent,attachment){
  const session=this.session?.id;if(!session)return;
  const button=make('button','attachment-link','📎 '+attachment.filename);button.type='button';parent.append(button);
  const get=async()=>{const response=await fetch(`/api/v1/sessions/${session}/chat/attachments/${attachment.id}`,{headers:{Authorization:'Bearer '+token}});if(!response.ok)throw new Error('Вложение недоступно');return response.blob();};
  button.onclick=async()=>{try{const url=URL.createObjectURL(await get());this.attachmentURLs.push(url);const a=make('a');a.href=url;a.download=attachment.filename;a.click();}catch(error){this.error(error.message);}};
  if(attachment.media_type.startsWith('image/')){try{const blob=await get();if(session!==this.session?.id)return;const image=make('img','attachment-image');image.alt=attachment.filename;image.src=URL.createObjectURL(blob);this.attachmentURLs.push(image.src);parent.append(image);}catch{}}
 },
 renderDraft(){$('chat-attachments').replaceChildren();this.draft.forEach((attachment,index)=>{const chip=make('span','attachment-chip',attachment.filename),remove=make('button',null,'×');remove.type='button';remove.onclick=()=>{this.draft.splice(index,1);this.renderDraft();};chip.append(remove);$('chat-attachments').append(chip);});},
 async upload(files){
  const session=this.session?.id;if(!session)return;
  for(const file of files){if(this.draft.length>=8){this.error('К сообщению можно прикрепить до 8 файлов');break;}if(file.size>8*1024*1024||!file.size){this.error('Размер файла должен быть от 1 байта до 8 МБ');continue;}
   try{const encoded=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.split(',')[1]);reader.onerror=reject;reader.readAsDataURL(file);});
    const mime=['image/png','image/jpeg','image/webp','image/gif','application/pdf','text/plain','text/markdown'].includes(file.type)?file.type:'application/octet-stream';
    const id=crypto.randomUUID(),{data}=await api(`/sessions/${session}/chat/attachments/${id}`,{method:'PUT',body:JSON.stringify({filename:file.name,media_type:mime,content:encoded})});
    if(this.session?.id===session){this.draft.push(data);this.renderDraft();}
   }catch(error){this.error(error.message);}
  }
 },
 async send(){
  if(!this.session||this.busy||this.sending)return;const text=$('chat-input').value;if(!text.trim()&&!this.draft.length)return;
  const session=this.session.id,attachments=this.draft.map(v=>v.id);
  const model=this.modelChoice||null;
  const same=this.pendingSend?.text===text&&this.pendingSend?.model===model&&JSON.stringify(this.pendingSend.attachments)===JSON.stringify(attachments);
  const pending=same?this.pendingSend:{id:crypto.randomUUID(),text,attachments,model};this.pendingSend=pending;this.sending=true;this.updateButtons();$('chat-error').hidden=true;
  try{await api(`/sessions/${session}/chat/messages/${pending.id}`,{method:'PUT',body:JSON.stringify({text,attachments,...(model?{model}:{})})});
   if(this.session?.id!==session)return;
   this.apply({kind:'user',turn_id:pending.id,item_id:pending.id,text,data:{attachments:this.draft}});this.busy=true;this.activeTurn=pending.id;$('chat-input').value='';this.draft=[];this.renderDraft();await this.loadHistory();
  }catch(error){this.error(error.message+' При повторной отправке неизменённого сообщения используется тот же ID.');}
  finally{this.sending=false;this.updateButtons();}
 },
 async control(action,extra={},id=crypto.randomUUID()){
  if(!this.session)return;const {data}=await api(`/sessions/${this.session.id}/chat/control`,{method:'POST',body:JSON.stringify({id,action,...extra})});return data;
 },
 async setup(event){
  event.preventDefault();const agent=this.setupAgent;$('connect-submit').disabled=true;$('connect-status').textContent='Подключаем…';
  try{
   if($('connect-method').value==='device'){
    if(!this.session||this.session.agent_type!==agent||this.session.scope!==this.directory||this.session.status!=='Running')await this.launch(agent);
    if(this.busy)throw new Error('Дождитесь завершения ответа агента');
    this.authRequested=true;this.authPending=true;this.updateButtons();await this.control('auth_start');$('connect-status').textContent='Получаем код входа…';
   }else{
    const model=$('connect-model').value.trim(),url=$('connect-url').value.trim(),key=$('connect-key').value;
    if(!key){throw new Error('Укажите API-ключ или откройте расширенные настройки');}
    if(agent==='opencode'&&(!model||!url))throw new Error('Укажите адрес API и ID модели');
    const content=buildAgentConfig(agent,model,url,key),{data:previous}=await api('/agent-settings/'+agent);
    await api('/agent-settings/'+agent,{method:'PUT',body:JSON.stringify({content,expected_revision:previous.revision})});
    $('connect-key').value='';$('connect-agent').close();await loadAgentSettings();await this.startAgent(agent,{force:true});
   }
  }catch(error){this.authRequested=false;this.authPending=false;this.updateButtons();$('connect-status').textContent=error.message;}
  finally{$('connect-submit').disabled=this.authRequested;}
 }
};
window.OceanChat=Chat;
for(const button of document.querySelectorAll('.agent-launch'))button.onclick=()=>Chat.startAgent(button.dataset.agent);
$('refresh-history').onclick=()=>Chat.loadHistory().catch(e=>message(e.message));
$('chat-compose').onsubmit=e=>{e.preventDefault();Chat.send();};
$('chat-input').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();Chat.send();}};
$('chat-input').addEventListener('paste',e=>{const images=Array.from(e.clipboardData.files);if(images.length){e.preventDefault();Chat.upload(images);}});
$('chat-attach').onclick=()=>$('chat-file-input').click();$('chat-file-input').onchange=e=>{Chat.upload(Array.from(e.target.files));e.target.value='';};
$('chat-feed').ondragover=e=>e.preventDefault();$('chat-feed').ondrop=e=>{e.preventDefault();if(!Chat.busy&&Chat.session?.status==='Running')Chat.upload(Array.from(e.dataTransfer.files));};
$('chat-cancel').onclick=()=>Chat.control('cancel',{turn_id:Chat.activeTurn}).catch(e=>Chat.error(e.message));
$('chat-end').onclick=()=>$('stop').click();$('chat-config').onclick=()=>showAgentSettings(Chat.session.agent_type);
$('chat-account').onclick=()=>Chat.showConnect(Chat.session.agent_type);
$('chat-model').onchange=()=>{Chat.modelChoice=$('chat-model').value;if(Chat.session)sessionStorage.setItem('ocean-chat-model/'+Chat.session.id,Chat.modelChoice);};
$('connect-form').onsubmit=e=>Chat.setup(e);$('connect-close').onclick=()=>$('connect-agent').close();
$('connect-agent').addEventListener('close',()=>{if(Chat.authRequested)Chat.control('auth_cancel').catch(()=>{});Chat.authRequested=false;Chat.authPending=false;Chat.updateButtons();$('connect-key').value='';$('connect-auth-code').value='';$('connect-link').removeAttribute('href');});
$('connect-code-form').onsubmit=async event=>{event.preventDefault();const code=$('connect-auth-code').value.trim();if(!code)return;$('connect-code-submit').disabled=true;try{await Chat.control('auth_code',{code});$('connect-auth-code').value='';$('connect-status').textContent='Проверяем вход…';}catch(error){$('connect-status').textContent=error.message;$('connect-code-submit').disabled=false;}};
$('connect-method').onchange=()=>{$('connect-api-fields').hidden=$('connect-method').value!=='api';$('connect-submit').textContent=$('connect-method').value==='api'?'Сохранить и открыть чат':Chat.setupAgent==='claude'?'Войти через аккаунт Claude':'Войти через ChatGPT';};
$('connect-advanced').onclick=()=>{const agent=Chat.setupAgent;Chat.pendingAdvanced=agent;$('connect-agent').close();showAgentSettings(agent);};
setInterval(()=>{
 Chat.renderDirectorySessions();
 if(token&&!document.hidden&&$('project').value)Chat.loadHistory().catch(()=>{});
},10000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&token)Chat.loadHistory().catch(()=>{});});
document.addEventListener('agent-config-saved',async event=>{if(Chat.pendingAdvanced===event.detail.agent){Chat.pendingAdvanced=null;$('agent-dialog').close();await Chat.startAgent(event.detail.agent,{force:true});}});
})();
