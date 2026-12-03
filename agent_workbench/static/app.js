import {installStudio,splitWords} from './studio.mjs';
import {interestTopics,growthTopics,imageTopics,researchTopics,videoGroups,fold} from './record-view.mjs';
'use strict';
const $ = (q, root = document) => root.querySelector(q);
const $$ = (q, root = document) => [...root.querySelectorAll(q)];
const h = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const copy = value => JSON.parse(JSON.stringify(value));
const state = {csrf:'', config:null, revision:0, saved:null, meta:null, overview:null, dirty:false, view:'overview', generation:0, preview:null};
const titles = {overview:['WORKSPACE OVERVIEW','总览','查看运行状态、用量和最近记录。'], character:['CHARACTER & RULES','角色与规则','从空白开始定义角色。规则可以按私聊、群聊分别配置。'], features:['CAPABILITIES & BUDGET','功能与预算','按需启用功能，并设置同一份每日费用额度。'], memories:['MEMORY & CURIOSITY','记忆与兴趣','只展示运行端实际保存的记录，保留内容来源。'], events:['ACTIVITY JOURNAL','行为记录','查看实际执行过的行动。展开标题，阅读完整记录。'], settings:['MODEL & SETTINGS','模型与设置','连接自己的模型，设置工作空间名称和显示别名。']};
const fieldLabels = {'role.name':'角色名称','role.pronouns':'称呼与人称','role.background':'角色背景','role.personality':'性格与边界','role.speaking_style':'表达习惯','role.background_enabled':'使用背景人设','role.keywords':'性格关键词','role.catchphrases':'口癖与表达的感情','budget.cost_limit_enabled':'每日费用限制','budget.token_limit_enabled':'每日 token 限制','budget.daily_token_limit':'每日 token 上限','rules':'行为规则','model.provider':'模型提供方','connections.provider_id':'AstrBot 模型连接','model.name':'模型名称','model.base_url':'接口地址','model.api_key_env':'密钥环境变量名','model.supports_images':'图像能力','model.input_per_million':'输入价格','model.cached_input_per_million':'缓存输入价格','model.output_per_million':'输出价格','budget.daily_limit':'每日共用预算','budget.timezone':'预算时区','budget.max_context_tokens':'上下文上限','budget.max_tool_calls':'工具调用上限','console.title':'控制台名称','console.group_aliases':'群显示别名'};
const bridge=window.AstrBotPluginView||window.AstrBotPluginPage;
let toastTimer;

function toast(message) { const el=$('#toast');el.textContent=message;el.hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.hidden=true,4500); }
function setMenu(open) { document.body.classList.toggle('menu-open',open);$('#backdrop').hidden=!open;$('#menu').setAttribute('aria-expanded',String(open)); }
async function api(path, body) {
  if(bridge){await bridge.ready();return body===undefined?await bridge.apiGet('console',{path}):await bridge.apiPost('console',{path,body});}
  const response=await fetch(path, {method:body===undefined?'GET':'POST', credentials:'same-origin', headers:body===undefined?{}:{'Content-Type':'application/json','X-CSRF-Token':state.csrf}, body:body===undefined?undefined:JSON.stringify(body)});
  const data=await response.json();
  if(response.status===401) {$('#login').hidden=false;state.csrf='';}
  if(!response.ok)throw Error(data.error||'操作没有完成');
  return data;
}
function empty(message) { return `<div class="empty"><div class="empty-mark" aria-hidden="true">○</div>${h(message)}</div>`; }
function card(title,body,extra='') { return `<section class="card"><div class="card-head"><h2>${h(title)}</h2>${extra}</div>${body}</section>`; }
function money(micro) { return (micro/1000000).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:6}); }
function date(at) { return new Date(at*1000).toLocaleString('zh-CN',{hour12:false}); }
function get(path) { return path.split('.').reduce((v,k)=>v[k],state.config); }
function set(path,value) { const parts=path.split('.');const key=parts.pop();parts.reduce((v,k)=>v[k],state.config)[key]=value; }
function input(path,label,type='text',help='') {
  const value=get(path);return `<div class="field"><label for="f-${h(path)}">${h(label)}</label><input id="f-${h(path)}" data-bind="${h(path)}" type="${type}" value="${h(value)}"${type==='number'?' step="any" min="0"':''}>${help?`<small>${h(help)}</small>`:''}</div>`;
}
function textarea(path,label,help='') { return `<div class="field wide"><label for="f-${h(path)}">${h(label)}</label><textarea id="f-${h(path)}" data-bind="${h(path)}">${h(get(path))}</textarea>${help?`<small>${h(help)}</small>`:''}</div>`; }
function flag(path,label) { return `<label class="toggle-row"><span>${h(label)}</span><input data-bind="${h(path)}" type="checkbox" ${get(path)?'checked':''} aria-label="${h(label)}"></label>`; }
function markDirty() { state.dirty=true;$$('.save-button').forEach(b=>b.textContent='预览并保存'); }
function capture(el) {
  let value=el.type==='checkbox'?el.checked:['number','range'].includes(el.type)||el.dataset.number?Number(el.value):el.value;
  if(el.dataset.words)value=splitWords(el.value);
  if(el.dataset.json)value=JSON.parse(el.value);
  if(el.dataset.bind)set(el.dataset.bind,value);
  if(el.dataset.rule!==undefined)state.config.rules[Number(el.dataset.rule)][el.dataset.key]=value;
}
function collect() { $$('[data-bind],[data-rule]',$('#content')).forEach(capture); }
function connection() {
  const runtimes=state.overview?.runtimes||[];const online=runtimes.find(r=>r.online);
  const el=$('#connection');
  el.textContent=online?(online.config_applied?'运行端已连接':'等待应用配置'):(runtimes.length?'运行端离线':'未连接运行端');
  el.className='badge'+(online?(online.config_applied?' online':' pending'):'');
}
function heading() {
  const [eyebrow,title,subtitle]=titles[state.view];
  return `<div class="page-heading"><div><div class="eyebrow">${h(eyebrow)}</div><h1>${h(title)}</h1>${subtitle?`<p>${h(subtitle)}</p>`:''}</div>${['character','features','settings'].includes(state.view)?'<button class="button primary save-button" data-action="preview">预览并保存</button>':''}</div>`;
}
function showBrand() { document.title=state.config.console.title;$('#brand-title').textContent=state.config.console.title; }
function configLabel(path) {
  if(path.startsWith('features.'))return state.meta.features[path.split('.')[1]]+'开关';
  if(path.startsWith('console.group_aliases.'))return '群显示别名 · '+path.slice('console.group_aliases.'.length);
  return fieldLabels[path]||'配置项';
}
function formatValue(value) {
  if(value===null||value==='')return '未填写';
  if(typeof value==='boolean')return value?'开启':'关闭';
  if(Array.isArray(value))return value.length?value.map(r=>r&&typeof r==='object'&&r.instruction?`${r.enabled?'启用':'停用'} · ${r.name}\n${state.meta.scopes[r.scope]} · 优先级 ${r.priority}\n${r.instruction}`:r&&typeof r==='object'&&r.text?`${r.text}${r.emotion?'（'+r.emotion+'）':''}${r.context?' · '+r.context:''}`:String(r)).join('\n\n'):'未设置';
  if(typeof value==='object')return Object.entries(value).map(([k,v])=>`${k}：${v}`).join('\n')||'未填写';
  return String(value);
}
function diffMarkup(changes) {
  return changes.map(c=>`<div class="diff"><div class="diff-name">${h(configLabel(c.field))}</div><div class="diff-grid"><div class="diff-value before"><div class="diff-label">修改前</div>${h(formatValue(c.before))}</div><div class="diff-value"><div class="diff-label">修改后</div>${h(formatValue(c.after))}</div></div></div>`).join('');
}

const renderers={
  async overview() {
    const o=state.overview,b=o.budget;const online=o.runtimes.find(r=>r.online);
    const metrics=[['今日费用',`¥ ${money(b.used_micro)}`,b.cost_limit_enabled?`每日额度 ¥ ${money(b.limit_micro)}`:'未设每日金额上限'],['保留的记忆',o.counts.memories,'由运行端记录并注明来源'],['产生的兴趣',o.counts.interests,'从真实经历中逐渐积累'],['行动记录',o.counts.events,'展开可查看内容与来源']];
    const capabilities=Object.entries(state.meta.features).map(([k,label])=>{
      const enabled=state.config.features[k],available=!!online?.status.capabilities[k];
      return `<div class="rule-line"><span>${h(label)}</span><span>${enabled?(available?'已接入 · 可用':'已配置 · 等待接入'):'未启用'}</span></div>`;
    }).join('');
    const runtime=online?`<div class="state-orbit" aria-hidden="true"></div><div class="eyebrow">RUNTIME CONNECTED</div><div class="status-title">${h(state.config.role.name||'角色尚未命名')}</div><p class="muted small">${online.config_applied?'当前配置已由运行端确认。':'新配置已保存，正在等待运行端确认。'}</p><div class="rule-line"><span>运行状态</span><span>${h(({idle:'空闲',chatting:'聊天中',browsing:'浏览视频中',searching:'搜索中',paused:'已暂停',error:'需要检查'})[online.status.activity]||'未知')}</span></div><div class="rule-line"><span>最近连接</span><span>${h(date(online.seen))}</span></div>`:
      `<div class="state-orbit" aria-hidden="true"></div><div class="eyebrow">RUNTIME STATUS</div><div class="status-title">${state.config.role.name?h(state.config.role.name):'尚未配置角色'}</div><p class="muted small">${o.runtimes.length?'运行端暂时离线，现有记录仍可查看。':'运行端尚未连接。可先保存配置。'}</p><div class="note">${o.runtimes.length?'配置的保存与运行端的实际执行分别记录。':'运行端连接后才会执行已开启的功能。'}</div><a class="mini-link" href="#character">编辑角色与规则 ↗</a>`;
    const budget=`<div class="card-body"><div class="eyebrow">SHARED DAILY BUDGET</div><div class="budget-value">¥ ${money(b.used_micro)}<small>${b.cost_limit_enabled?'/ ¥ '+money(b.limit_micro):'费用限制已关闭'}</small></div><progress aria-label="今日预算使用比例" value="${b.used_micro}" max="${Math.max(1,b.limit_micro)}"></progress><div class="rule-line"><span>今日 token（含预留）</span><span>${Number(b.tokens.used).toLocaleString()}${b.token_limit_enabled?' / '+Number(b.daily_token_limit).toLocaleString():' · 限制已关闭'}</span></div><div class="rule-line"><span>预算日期</span><span>${h(b.day)} · ${h(b.timezone)}</span></div><p class="small muted no-margin">仅统计运行端实际写入的费用记录。运行端在付费调用前预留费用，实际用量返回后结算。</p></div>`;
    return `<div class="grid stats">${metrics.map(([label,value,note])=>`<section class="card stat"><div class="stat-label">${label}</div><div class="stat-value">${value}</div><small>${h(note)}</small></section>`).join('')}</div><div class="grid two-col"><div class="grid">${card('当前状态',`<div class="card-body">${runtime}</div>`,`<span class="badge">配置版本 ${o.revision}</span>`)}${card('费用与额度',budget)}</div>${card('功能连接',`<div class="card-body">${capabilities}<p class="note spaced">开关决定是否允许使用；“可用”需要运行端确认能力已接入。</p></div>`)}</div>`;
  },
  async memories() {
    const [memories,interests]=await Promise.all([api('/api/memories'),api('/api/interests')]);
    const memoryRows=memories.items.map(r=>`<details class="record"><summary>${h(r.content.slice(0,64))}${r.content.length>64?'…':''}</summary><div class="record-body"><div class="record-meta">${h(r.subject)} · ${h(date(r.updated))}</div><p>${h(r.content)}</p><p>来源：${h(r.source)}</p></div></details>`).join('');
    const interestRows=interestTopics(interests.topics||[]);
    return `<div class="grid equal">${card('保留的记忆',memoryRows||empty('还没有实际记录的记忆。'),`<span class="count">${memories.items.length} 条</span>`)}${card('正在形成的兴趣',interestRows||empty('还没有实际产生的兴趣。'),`<span class="count">${interests.items.length} 条</span>`)}</div>`;
  },
  async events() {
    const [events,audit]=await Promise.all([api('/api/events'),api('/api/audit')]);
    const eventRows=events.items.map(r=>`<details class="record"><summary>${h(r.title)}</summary><div class="record-body"><div class="record-meta">${h(date(r.created))} · ${h(({bilibili:'B站',search:'搜索',chat:'聊天',schedule:'日程',emotion:'情绪'})[r.kind]||r.kind)}</div><p>${h(r.body)}</p>${safeLink(r.url)}</div></details>`).join('');
    const auditRows=audit.items.map(r=>`<details class="record"><summary>配置版本 ${r.revision} · ${r.changes.length} 项修改</summary><div class="record-body"><div class="record-meta">${h(date(r.created))}</div>${diffMarkup(r.changes)}</div></details>`).join('');
    return `<div class="grid equal">${card('实际行动',eventRows||empty('运行端接入后，实际行动会记录在这里。'))}${card('配置修改记录',auditRows||empty('还没有保存过配置修改。'))}</div>`;
  },

};
function safeLink(url) {
  if(!url)return '';
  try { const parsed=new URL(url);if(!['https:','http:'].includes(parsed.protocol))return '';return `<a href="${h(parsed.href)}" target="_blank" rel="noopener noreferrer">打开来源 ↗</a>`; }catch{return '';}
}

Object.assign(titles,{
  emotion:['EMOTION & CHANGE','情绪与变化','从实际事件看情绪的变化；没有记录时保留空白。'],
  bilibili:['VIDEO & DISCOVERY','B站','浏览产生经历，感兴趣的内容继续追查。'],
  schedule:['PLAN & DIARY','日程与日记','已保存的角色安排，与有来源的实际经历分别记录。'],
  growth:['GROWTH & COGNITION','成长与认知','保留形成、修正和退回的依据。']
});

function readable(value) {return `<pre class="readable">${h(JSON.stringify(value,null,2))}</pre>`;}
function records(items,titleFn,bodyFn) {return items.map(r=>`<details class="record"><summary>${h(titleFn(r))}</summary><div class="record-body">${bodyFn(r)}</div></details>`).join('');}
function snapshotNote(data) {return `<p class="small muted">${data.ready?'最近同步 '+h(date(data.updated)):'运行端尚未提供记录'}</p>`;}
const dimensions={mood:'心情',energy:'精力',curiosity:'好奇',stress:'压力',confidence:'信心'};
renderers.emotion=async()=>{
 const d=await api('/api/core/emotion'),values=d.data?.current;
 const history=d.history||[],colors=['#6b8a5b','#a5885b','#669590','#b8847e','#8a86a2'];
 const chart=history.length>1?`<svg class="emotion-chart" viewBox="0 0 600 180" role="img" aria-label="最近一天情绪变化折线图"><path d="M10 10V170H590" stroke="#dbe3d4" fill="none"/>${Object.keys(dimensions).map((key,i)=>`<polyline points="${history.map((r,n)=>`${10+n/(history.length-1)*580},${170-((r.values[key]??0)+(key==='mood'?1:0))/(key==='mood'?2:1)*160}`).join(' ')}" fill="none" stroke="${colors[i]}" stroke-width="2"/>`).join('')}</svg>`:empty('有两次以上实际记录后，这里会形成变化曲线。');
 return `<div class="grid equal">${card('当前情绪',values?`<div class="card-body">${Object.entries(dimensions).map(([k,v])=>`<div class="rule-line"><span>${v}</span><span>${Number(values[k]||0).toFixed(2)}</span></div>`).join('')}${snapshotNote(d)}</div>`:empty('还没有运行端的情绪状态。'))}${card('最近一天',chart+'<div class="chart-legend">'+Object.values(dimensions).map((name,i)=>`<span><i class="series-${i}"></i>${name}</span>`).join('')+'</div>')}</div><div class="grid spaced">${card('情绪如何影响选择',records([...(d.transitions||[]),...(Array.isArray(d.changes)?d.changes:[])],r=>r.label||('情绪变化 · '+date(r.at)),r=>r.choice?`<p>${h(r.evidence)}</p><p>${h(r.choice.focus||'')}</p><p>${h(r.choice.effort||'')}</p>`:`<p>${h(r.signal)}</p>${Object.entries(dimensions).map(([k,label])=>`<div class="rule-line"><span>${label}</span><span>${Number(r.before[k]||0).toFixed(2)} → ${Number(r.after[k]||0).toFixed(2)}</span></div>`).join('')}`)||empty('没有实际选择记录。'))}</div>`;
};
renderers.schedule=async()=>{
 const d=await api('/api/core/schedule'),plan=d.data;
 const blocks=plan?[...(plan.elapsed_plan_blocks||[]),plan.current,...(plan.remaining_plan_blocks||[])].filter(Boolean):[];
 return `<div class="grid equal">${card('今天的角色安排',plan?`<div class="card-body"><p class="note">这是已保存的虚构生活安排。时间经过不代表完成活动。</p><div class="record-meta">${h(plan.date)} · ${h(plan.time)}</div>${blocks.map(b=>`<div class="plan-line ${b===plan.current?'current':''}"><span>${h(b.start_time)}—${h(b.end_time)}</span><div>${h(b.label)}<small>${h(b.location||'地点未设置')}</small></div></div>`).join('')}${snapshotNote(d)}</div>`:empty('固定安排与日常安排均为空，可在功能参数中配置。'))}${card('有来源的日记',`<div class="card-body"><label for="diary-day">选择日期</label><input type="date" id="diary-day"><button class="button secondary spaced" data-action="read-diary">查看日记</button><div id="diary-content">${empty('选择日期后读取实际保存的日记。')}</div></div>`)}</div>`;
};
renderers.growth=async()=>{
 const d=await api('/api/core/growth'),dev=d.development||{},cognition=d.cognition||{},milestones=d.milestones||{};
 const view=d.record_view||{};
 const represented=new Set((view.topics||[]).flatMap(group=>(group.questions||[]).map(row=>row.id)));
 const questions=(dev.questions||[]).filter(row=>row.state==='open'&&!represented.has(row.id));
 const otherQuestions=questions.length?fold('其他待解问题',records(questions,r=>r.question||r.topic,r=>`<p>${h(r.reason)}</p><p class="record-meta">${h(date(r.updated))}</p>`),`${questions.length} 条`):'';
 const revisions=records(cognition.items||[],r=>r.topic||r.content?.slice(0,50)||'认知记录',r=>`<p>${h(r.content)}</p><p>${h(r.reason||'')}</p><p>确定程度：${h(r.certainty)} · ${h(r.state)}</p><p class="record-meta">${h(date(r.occurred))}</p>`);
 const events=records(milestones.events||[],r=>r.topic||r.content||'成长节点',r=>`<p>${h(r.content)}</p><p>${h(r.quote||'')}</p><p class="record-meta">${h(date(r.at))} · ${r.valid?'依据仍有效':'依据已变更'}</p>`);
 return `<div class="grid equal growth-modules"><div data-growth-module="interests">${card('兴趣与了解',`<div class="card-body">${growthTopics(view)}${otherQuestions}</div>`)}</div><div data-growth-module="images">${card('收藏图片',`<div class="card-body">${imageTopics(view,{bridge:!!bridge})}</div>`)}</div><div data-growth-module="cognition">${card('认知与修正',`<div class="card-body">${revisions?fold('查看认知记录',revisions,`${cognition.items.length} 条`):empty('还没有形成或修正的认知。')}</div>`)}</div><div data-growth-module="milestones">${card('成长节点',`<div class="card-body">${events?fold('查看成长节点',events,`${milestones.events.length} 条`):empty('还没有实际节点。')}</div>`)}</div></div>`;
};
renderers.bilibili=async()=>{
 const [d,research]=await Promise.all([api('/api/core/bilibili'),api('/api/core/research')]);
 const data=d.data||{},s=data.status||{},stats=data.statistics||{},items=data.items||[];
 items.sort((a,b)=>Number(b.liked)-Number(a.liked)||b.created-a.created);
 const metrics=[['实际分析',stats.reviewed||0],['有字幕',items.filter(i=>i.subtitle_count).length],['有拼图',items.filter(i=>i.montage_count).length]];
 const phases={idle:'空闲',feed:'获取候选',reading:'读取片段',reflecting:'理解与记录',budget_or_pause:'额度不足或已暂停',complete:'已完成'};
 const status=`<div class="card-body"><div class="rule-line"><span>浏览阶段</span><span>${h(phases[s.phase]||s.phase||'尚未开始')}</span></div><div class="rule-line"><span>运行模式</span><span>${get('runtime.mode')==='mock'?'模拟':'正式'}</span></div><div class="rule-line"><span>自主浏览</span><span>${s.scheduled_enabled?'已允许':'未启用'}</span></div><div class="rule-line"><span>评论与点赞</span><span>${get('features.comments')?'评论开启':'评论关闭'} · ${get('features.likes')?'点赞开启':'点赞关闭'}</span></div><p class="small muted">费用见首页共用账本；未知用量保留预留费用。</p>${snapshotNote(d)}<button class="button secondary" data-action="bili-login" ${get('runtime.mode')!=='live'||!get('features.bilibili')?'disabled':''}>扫码登录自己的 B站</button><p class="small muted">仅正式模式且 B站功能开启时可扫码。账号只在本机确认保存。</p></div>`;
 const statistics=`<div class="card-body"><div class="mini-stats">${metrics.map(([name,value])=>`<div><strong>${value}</strong><small>${name}</small></div>`).join('')}</div>${['category','content_kind','ips','keywords'].map((k,i)=>`<div class="stat-group"><span>${['分区','内容种类','作品 / IP','关键词'][i]}</span><p>${(stats[k]||[]).slice(0,8).map(r=>`<span class="tag">${h(r.name)} · ${r.count}</span>`).join('')||'暂无记录'}</p></div>`).join('')}</div>`;
 const renderVideo=r=>`<details class="record video-record" data-video="${h(r.bvid)}"><summary>${h(r.title)}</summary><div class="record-body video-detail">${empty('正在读取视频依据…')}</div></details>`;
 const videos=videoGroups(data.record_view,items,renderVideo);
 const investigations=researchTopics(research);
 return `<div class="grid equal">${card('浏览状态',status)}${card('视频统计',statistics)}</div><div class="grid equal spaced">${card('刷到什么',videos||empty('没有实际视频记录。'),`<span class="count">${items.length} 条</span>`)}${card('看完又查了什么',investigations||empty('还没有实际追查的主题。'))}</div>`;
};
async function loadVideo(el) {
 if(el.dataset.loaded)return;
 const r=(await api('/api/core/video?bvid='+encodeURIComponent(el.dataset.video))).data;
 if(!r){$('.video-detail',el).innerHTML=empty('完整记录暂不可读取。');return;}
 const e=r.evidence||{};
 $('.video-detail',el).innerHTML=`<div class="record-meta">${h(date(r.created))} · ${h(r.creator)} · ${h(r.state)}</div><p>${h(r.reflection||'尚未形成感想')}</p><p>分析记账 ¥ ${money(r.cost||0)} · ${e.liked?'感兴趣':'兴趣未确认'}</p><p>${h(e.description||'')}</p>${safeLink('https://www.bilibili.com/video/'+r.bvid)}${Array.from({length:Math.min(20,e.montage_count||0)},(_,i)=>`<img class="montage" loading="lazy" alt="带时间戳的视频抽帧拼图 ${i+1}" ${bridge?'data-montage':'src'}="/api/core/montage?bvid=${h(r.bvid)}&index=${i}">`).join('')}<details class="source-detail"><summary>字幕与解码依据</summary>${readable({subtitles:e.subtitles,decoding:e.decoding,decoded_excerpts:e.decoded_excerpts,understanding:e.understanding,frames:e.frames})}</details><details class="source-detail"><summary>评论提交与可见性</summary>${readable(r.comments||[])}</details><p class="small muted">片段与字幕不代表完整看完。缓存拼图到期后可能不可用。</p>`;
 if(bridge)for(const img of $$('img[data-montage]',el)){try{img.src=(await api(img.dataset.montage)).image_data;}catch{img.alt='拼图缓存不可用';}}
 el.dataset.loaded='1';
}
$('#content').addEventListener('toggle',event=>{const el=event.target;if(el.matches?.('.video-record')&&el.open)loadVideo(el).catch(error=>toast(error.message));},true);
$('#content').addEventListener('toggle',event=>{
 const el=event.target;
 if(!bridge||!el.open||!el.matches?.('.gallery-topic'))return;
 for(const img of $$('img[data-gallery]',el)){
  const path=img.dataset.gallery;if(!path)continue;delete img.dataset.gallery;
  api(path).then(data=>img.src=data.image_data).catch(()=>{img.alt='图片缓存不可用';});
 }
},true);
$('#content').addEventListener('click',async event=>{
 const action=event.target.closest('[data-action]')?.dataset.action;
 try{
 if(action==='read-diary') {const day=$('#diary-day').value;if(!day)return toast('请先选择日期');const d=await api('/api/core/diary?day='+encodeURIComponent(day));$('#diary-content').innerHTML=d.ready&&d.data?.entry?.body?`<article class="diary-text"><p class="record-meta">${h(d.data.date)}</p><p>${h(d.data.entry.body)}</p></article>`:empty(d.data?.recovery?.label||'当天还没有保存日记。');}
 if(action==='bili-login'){state.qrKey='';$('#qr-image').removeAttribute('src');$('#qr-status').textContent='获取二维码中…';$('#qr-login').showModal();const r=await api('/api/bilibili/login',{action:'start'});if(!r.ok)throw Error(r.reason||'无法获取二维码');state.qrKey=r.key;$('#qr-image').src='data:image/svg+xml;base64,'+btoa(unescape(encodeURIComponent(r.svg)));$('#qr-status').textContent='请使用自己的 B站账号扫码，然后核对状态。';}
 }catch(error){toast(error.message);$('#qr-status').textContent=error.message;}
});
$('#qr-poll').addEventListener('click',async()=>{try{const r=await api('/api/bilibili/login',{action:'poll',qr_key:state.qrKey});$('#qr-status').textContent=r.account?'扫码账号：'+r.account.name+'（'+r.account.mid+'）':'登录状态：'+(r.state||r.reason||'等待扫码');}catch(error){toast(error.message);}});
$('#qr-save').addEventListener('click',async()=>{try{const r=await api('/api/bilibili/login',{action:'confirm',qr_key:state.qrKey,key:$('#qr-key').value,confirm:$('#qr-confirm').checked});if(!r.ok)throw Error(r.reason||'账号尚未确认');$('#qr-login').close();toast('账号已在本机确认保存');}catch(error){toast(error.message);}finally{$('#qr-key').value='';}});
$('#qr-close').addEventListener('click',()=>$('#qr-login').close());
$('#qr-login').addEventListener('close',()=>{$('#qr-key').value='';$('#qr-confirm').checked=false;api('/api/bilibili/login',{action:'cancel'}).catch(()=>{});});

async function render() {
  const expanded=new Set($$('details[open][data-studio-detail]',$('#content')).map(el=>el.dataset.studioDetail));
  const id=++state.generation;const body=await renderers[state.view]();if(id!==state.generation)return;
  $('#content').innerHTML=heading()+body;
  $$('details[data-studio-detail]',$('#content')).forEach(el=>el.open=expanded.has(el.dataset.studioDetail));
  $$('nav a').forEach(a=>a.classList.toggle('active',a.dataset.view===state.view));
  connection();showBrand();
}
async function load() {
  const [meta,snap,overview]=await Promise.all([api('/api/session'),api('/api/config'),api('/api/overview')]);
  state.meta=meta;state.csrf=meta.csrf;state.revision=snap.revision;state.config=copy(snap.config);state.saved=copy(snap.config);state.overview=overview;state.dirty=false;
  state.view=Object.hasOwn(titles,location.hash.slice(1))?location.hash.slice(1):(studio.needsSetup(state.config)?'setup':'overview');
  if(!location.hash)history.replaceState(null,'','#'+state.view);
  $('#login').hidden=true;await render();
}
async function preview() {
  try { collect();studio.prepare();const data=await api('/api/config/preview',{revision:state.revision,config:state.config});
    if(!data.changes.length){if(state.view==='setup'){state.dirty=false;history.replaceState(null,'','#overview');state.view='overview';await render();return toast('先保留这份空白配置，以后可以继续调整');}return toast('配置没有变化');}
    state.preview=data.token;$('#preview-changes').innerHTML=diffMarkup(data.changes);$('#commit-key').value='';$('#commit-confirm').checked=false;$('#commit-error').textContent='';$('#preview').showModal();
  }catch(error){toast(error.message);}
}

$('#login-form').addEventListener('submit',async event=>{
  event.preventDefault();const button=$('button',event.currentTarget);button.disabled=true;
  try { const data=await api('/api/login',{key:$('#login-key').value});$('#login-key').value='';state.csrf=data.csrf;$('#login-error').textContent='';await load(); }
  catch(error){$('#login-error').textContent=error.message;}finally{button.disabled=false;}
});
$('#commit-form').addEventListener('submit',async event=>{
  event.preventDefault();$('#commit-button').disabled=true;
  try { await api('/api/config/commit',{token:state.preview,key:$('#commit-key').value,confirm:$('#commit-confirm').checked});$('#preview').close();if(state.view==='setup'){state.dirty=false;history.replaceState(null,'','#overview');state.view='overview';}await load();toast('配置已保存，等待运行端确认应用'); }
  catch(error){$('#commit-error').textContent=error.message;}finally{$('#commit-key').value='';$('#commit-button').disabled=false;}
});
for(const id of ['close-preview','cancel-preview'])$('#'+id).addEventListener('click',()=>$('#preview').close());
$('#preview').addEventListener('close',()=>{$('#commit-key').value='';state.preview=null;});
$('#content').addEventListener('input',event=>{if(event.target.matches('[data-bind],[data-rule]')){try{capture(event.target);}catch{}markDirty();}});
$('#content').addEventListener('change',event=>{if(event.target.matches('[data-bind],[data-rule]')){try{capture(event.target);}catch(error){toast('输入格式不正确，请核对后再保存');}markDirty();}});
$('#content').addEventListener('click',async event=>{
  const el=event.target.closest('[data-action]');if(!el)return;
  if(el.dataset.action==='preview')return preview();
  if(!['add-rule','remove-rule'].includes(el.dataset.action))return;
  try { collect();
    if(el.dataset.action==='add-rule')state.config.rules.push({id:crypto.randomUUID(),name:'',scope:'all',priority:50,instruction:'',enabled:true});
    if(el.dataset.action==='remove-rule')state.config.rules.splice(Number(el.dataset.index),1);
    markDirty();await render();
  }catch(error){toast('请先修正当前输入内容');}
});
document.addEventListener('click',event=>{
  const a=event.target.closest('a[href^="#"]');if(!a)return;
  const view=a.hash.slice(1);if(!Object.hasOwn(titles,view))return;
  event.preventDefault();if(view===state.view){setMenu(false);return;}
  if(state.dirty&&!confirm('有尚未保存的修改。离开此页并放弃这些修改？'))return;
  if(state.dirty){state.config=copy(state.saved);state.dirty=false;}
  location.hash=view;setMenu(false);
});
window.addEventListener('hashchange',()=>{
  if(!state.config)return;
  if(state.dirty){
    if(!confirm('有尚未保存的修改。离开此页并放弃这些修改？')){history.replaceState(null,'','#'+state.view);return;}
    state.config=copy(state.saved);state.dirty=false;
  }
  state.view=Object.hasOwn(titles,location.hash.slice(1))?location.hash.slice(1):'overview';render().catch(error=>toast(error.message));
});
window.addEventListener('beforeunload',event=>{if(state.dirty){event.preventDefault();event.returnValue='';}});
$('#menu').addEventListener('click',()=>setMenu(!document.body.classList.contains('menu-open')));
$('#backdrop').addEventListener('click',()=>setMenu(false));
$('#refresh').addEventListener('click',()=>{if(state.dirty&&!confirm('重新加载会放弃尚未保存的修改，继续？'))return;load().catch(error=>toast(error.message));});
$('#logout').addEventListener('click',async()=>{
  if(state.dirty&&!confirm('有尚未保存的修改，仍要退出？'))return;
  try {await api('/api/logout',{});state.dirty=false;state.config=null;state.saved=null;state.overview=null;state.csrf='';$('#content').replaceChildren();$('#login').hidden=false;setMenu(false);}catch(error){toast(error.message);}
});
setInterval(async()=>{if(!state.csrf||!['overview','memories','events','emotion','bilibili','growth','schedule'].includes(state.view)||state.dirty||!$('#login').hidden)return;try{state.overview=await api('/api/overview');if(state.overview.revision!==state.revision)await load();else if(!$('#content details[open]')&&!$('#content input:focus'))await render();else connection();}catch{}},20000);
if(bridge){$('#logout').hidden=true;for(const id of ['commit-key','qr-key']){const el=$('#'+id);el.required=false;el.hidden=true;document.querySelector('label[for="'+id+'"]').hidden=true;}}
const studio=installStudio({state,titles,renderers,$,$$,h,input,textarea,flag,card,empty,toast,markDirty,collect,render,preview,api});
load().catch(error=>{if(!state.csrf)$('#login').hidden=false;else toast(error.message);});
