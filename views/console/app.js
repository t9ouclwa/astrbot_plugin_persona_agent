'use strict';
const $ = (q, root = document) => root.querySelector(q);
const $$ = (q, root = document) => [...root.querySelectorAll(q)];
const h = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const copy = value => JSON.parse(JSON.stringify(value));
const state = {csrf:'', config:null, revision:0, saved:null, meta:null, overview:null, dirty:false, view:'overview', generation:0, preview:null};
const titles = {overview:['WORKSPACE OVERVIEW','总览','在这里连接角色设定、真实经历与日常行动。'], character:['CHARACTER & RULES','角色与规则','从空白开始定义角色。规则可以按私聊、群聊分别配置。'], features:['CAPABILITIES & BUDGET','功能与预算','按需启用功能，并设置同一份每日费用额度。'], memories:['MEMORY & CURIOSITY','记忆与兴趣','只展示运行端实际保存的记录，保留内容来源。'], events:['ACTIVITY JOURNAL','行为记录','查看实际执行过的行动。展开标题，阅读完整记录。'], settings:['MODEL & SETTINGS','模型与设置','连接自己的模型，设置工作空间名称和显示别名。']};
const fieldLabels = {'role.name':'角色名称','role.pronouns':'称呼与人称','role.background':'角色背景','role.personality':'性格与边界','role.speaking_style':'表达习惯','rules':'行为规则','model.provider':'模型提供方','model.name':'模型名称','model.base_url':'接口地址','model.api_key_env':'密钥环境变量名','model.supports_images':'图像能力','model.input_per_million':'输入价格','model.cached_input_per_million':'缓存输入价格','model.output_per_million':'输出价格','budget.daily_limit':'每日共用预算','budget.timezone':'预算时区','budget.max_context_tokens':'上下文上限','budget.max_tool_calls':'工具调用上限','console.title':'控制台名称','console.group_aliases':'群显示别名'};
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
  let value=el.type==='checkbox'?el.checked:el.type==='number'?Number(el.value):el.value;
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
  return `<div class="page-heading"><div><div class="eyebrow">${h(eyebrow)}</div><h1>${h(title)}</h1><p>${h(subtitle)}</p></div>${['character','features','settings'].includes(state.view)?'<button class="button primary save-button" data-action="preview">预览并保存</button>':''}</div>`;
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
  if(Array.isArray(value))return value.length?value.map(r=>r&&typeof r==='object'&&r.instruction?`${r.enabled?'启用':'停用'} · ${r.name}\n${state.meta.scopes[r.scope]} · 优先级 ${r.priority}\n${r.instruction}`:String(r)).join('\n\n'):'暂无规则';
  if(typeof value==='object')return Object.entries(value).map(([k,v])=>`${k}：${v}`).join('\n')||'未填写';
  return String(value);
}
function diffMarkup(changes) {
  return changes.map(c=>`<div class="diff"><div class="diff-name">${h(configLabel(c.field))}</div><div class="diff-grid"><div class="diff-value before"><div class="diff-label">修改前</div>${h(formatValue(c.before))}</div><div class="diff-value"><div class="diff-label">修改后</div>${h(formatValue(c.after))}</div></div></div>`).join('');
}

const renderers={
  async overview() {
    const o=state.overview,b=o.budget;const online=o.runtimes.find(r=>r.online);
    const metrics=[['今日费用',`¥ ${money(b.used_micro)}`,`每日额度 ¥ ${money(b.limit_micro)}`],['保留的记忆',o.counts.memories,'由运行端记录并注明来源'],['产生的兴趣',o.counts.interests,'从真实经历中逐渐积累'],['行动记录',o.counts.events,'展开可查看内容与来源']];
    const capabilities=Object.entries(state.meta.features).map(([k,label])=>{
      const enabled=state.config.features[k],available=!!online?.status.capabilities[k];
      return `<div class="rule-line"><span>${h(label)}</span><span>${enabled?(available?'已接入 · 可用':'已配置 · 等待接入'):'未启用'}</span></div>`;
    }).join('');
    const runtime=online?`<div class="state-orbit" aria-hidden="true"></div><div class="eyebrow">RUNTIME CONNECTED</div><div class="status-title">${h(state.config.role.name||'角色尚未命名')}</div><p class="muted small">${online.config_applied?'当前配置已由运行端确认。':'新配置已保存，正在等待运行端确认。'}</p><div class="rule-line"><span>运行状态</span><span>${h(({idle:'空闲',chatting:'聊天中',browsing:'浏览视频中',searching:'搜索中',paused:'已暂停',error:'需要检查'})[online.status.activity]||'未知')}</span></div><div class="rule-line"><span>最近连接</span><span>${h(date(online.seen))}</span></div>`:
      `<div class="state-orbit" aria-hidden="true"></div><div class="eyebrow">READY WHEN YOU ARE</div><div class="status-title">${state.config.role.name?h(state.config.role.name):'从一份空白角色开始'}</div><p class="muted small">${o.runtimes.length?'运行端暂时离线，现有记录仍可查看。':'工作空间已经准备好。配置自己的角色后，再连接 Agent 运行端。'}</p><div class="note">${o.runtimes.length?'配置的保存与运行端的实际执行分别记录。':'当前没有导入角色设定、聊天记录或账号数据。'}</div><a class="mini-link" href="#character">编辑角色与规则 ↗</a>`;
    const budget=`<div class="card-body"><div class="eyebrow">SHARED DAILY BUDGET</div><div class="budget-value">¥ ${money(b.used_micro)}<small>${b.cost_limit_enabled?'/ ¥ '+money(b.limit_micro):'费用限制已关闭'}</small></div><progress aria-label="今日预算使用比例" value="${b.used_micro}" max="${Math.max(1,b.limit_micro)}"></progress><div class="rule-line"><span>今日 token（含预留）</span><span>${Number(b.tokens.used).toLocaleString()}${b.token_limit_enabled?' / '+Number(b.daily_token_limit).toLocaleString():' · 限制已关闭'}</span></div><div class="rule-line"><span>预算日期</span><span>${h(b.day)} · ${h(b.timezone)}</span></div><p class="small muted no-margin">仅统计运行端实际写入的费用记录。运行端在付费调用前预留费用，实际用量返回后结算。</p></div>`;
    return `<div class="grid stats">${metrics.map(([label,value,note])=>`<section class="card stat"><div class="stat-label">${label}</div><div class="stat-value">${value}</div><small>${h(note)}</small></section>`).join('')}</div><div class="grid two-col"><div class="grid">${card('当前状态',`<div class="card-body">${runtime}</div>`,`<span class="badge">配置版本 ${o.revision}</span>`)}${card('费用与额度',budget)}</div>${card('功能连接',`<div class="card-body">${capabilities}<p class="note spaced">开关决定是否允许使用；“可用”需要运行端确认能力已接入。</p></div>`)}</div>`;
  },
  async character() {
    const rules=state.config.rules.map((r,i)=>`<section class="rule-editor"><div class="rule-top"><label class="check-row"><input type="checkbox" data-rule="${i}" data-key="enabled" ${r.enabled?'checked':''}>启用规则</label><button class="danger-link" data-action="remove-rule" data-index="${i}">删除</button></div><div class="form-grid"><div class="field"><label for="rule-name-${i}">名称</label><input id="rule-name-${i}" data-rule="${i}" data-key="name" value="${h(r.name)}"></div><div class="field"><label for="rule-scope-${i}">适用范围</label><select id="rule-scope-${i}" data-rule="${i}" data-key="scope">${Object.entries(state.meta.scopes).map(([k,v])=>`<option value="${k}" ${r.scope===k?'selected':''}>${h(v)}</option>`).join('')}</select></div><div class="field"><label for="rule-priority-${i}">优先级</label><input id="rule-priority-${i}" type="number" min="0" max="100" data-rule="${i}" data-key="priority" value="${r.priority}"></div><div class="field wide"><label for="rule-text-${i}">规则内容</label><textarea id="rule-text-${i}" data-rule="${i}" data-key="instruction">${h(r.instruction)}</textarea></div></div></section>`).join('');
    return `<div class="grid">${card('角色设定',`<div class="card-body"><div class="form-grid">${input('role.name','名称')}${input('role.pronouns','称呼与人称')}${textarea('role.background','背景','填写你自己创建的角色背景。')}${textarea('role.personality','性格与交往边界')}${textarea('role.speaking_style','表达习惯')}</div></div>`)}${card('行为规则',`<div class="card-body"><p class="small muted no-margin">高优先级规则先提供给运行端；相同优先级按保存顺序排列。具体语义冲突仍需要人工核对。</p>${rules||`<div class="rules-empty">${empty('还没有规则，可以从一条开始。')}</div>`}<button class="button secondary spaced" data-action="add-rule">＋ 添加规则</button></div>`,`<span class="inline-count">${state.config.rules.length} 条</span>`)}</div>`;
  },
  async features() {
    return `<div class="grid equal">${card('功能开关',`<div class="card-body"><div class="toggles">${Object.entries(state.meta.features).map(([k,v])=>flag('features.'+k,v)).join('')}</div><p class="note spaced">所有功能初始关闭。评论与点赞分别控制，开启它们前需要先开启 B站功能。</p></div>`)}${card('共用预算',`<div class="card-body"><div class="form-grid">${flag('budget.cost_limit_enabled','启用每日费用限制')}${input('budget.daily_limit','每日费用上限 / 元','number','开启费用限制时，0 表示没有可用额度。')}${flag('budget.token_limit_enabled','启用每日 token 限制')}${input('budget.daily_token_limit','每日输入加输出 token 上限','number','包含缓存输入；关闭限制后仍统计用量。')}${input('budget.timezone','每日重置时区','text','使用 IANA 时区名称。')}${input('budget.max_context_tokens','单次上下文上限 / tokens','number')}${input('budget.max_tool_calls','每轮工具调用上限','number')}</div><p class="note spaced">B站浏览和后续搜索可以使用同一份每日额度。修改额度不清空已有费用记录。</p></div>`)}</div>`;
  },
  async memories() {
    const [memories,interests]=await Promise.all([api('/api/memories'),api('/api/interests')]);
    const memoryRows=memories.items.map(r=>`<details class="record"><summary>${h(r.content.slice(0,64))}${r.content.length>64?'…':''}</summary><div class="record-body"><div class="record-meta">${h(r.subject)} · ${h(date(r.updated))}</div><p>${h(r.content)}</p><p>来源：${h(r.source)}</p></div></details>`).join('');
    const interestRows=interests.items.map(r=>`<details class="record"><summary>${h(r.topic)}</summary><div class="record-body"><div class="record-meta">${h(date(r.updated))}</div><p>${h(r.reason)}</p><p>来源：${h(r.source)}</p></div></details>`).join('');
    return `<div class="grid equal">${card('保留的记忆',memoryRows||empty('还没有实际记录的记忆。'),`<span class="count">${memories.items.length} 条</span>`)}${card('正在形成的兴趣',interestRows||empty('还没有实际产生的兴趣。'),`<span class="count">${interests.items.length} 条</span>`)}</div>`;
  },
  async events() {
    const [events,audit]=await Promise.all([api('/api/events'),api('/api/audit')]);
    const eventRows=events.items.map(r=>`<details class="record"><summary>${h(r.title)}</summary><div class="record-body"><div class="record-meta">${h(date(r.created))} · ${h(({bilibili:'B站',search:'搜索',chat:'聊天',schedule:'日程',emotion:'情绪'})[r.kind]||r.kind)}</div><p>${h(r.body)}</p>${safeLink(r.url)}</div></details>`).join('');
    const auditRows=audit.items.map(r=>`<details class="record"><summary>配置版本 ${r.revision} · ${r.changes.length} 项修改</summary><div class="record-body"><div class="record-meta">${h(date(r.created))}</div>${diffMarkup(r.changes)}</div></details>`).join('');
    return `<div class="grid equal">${card('实际行动',eventRows||empty('运行端接入后，实际行动会记录在这里。'))}${card('配置修改记录',auditRows||empty('还没有保存过配置修改。'))}</div>`;
  },
  async settings() {
    return `<div class="grid">${card('模型连接',`<div class="card-body"><div class="form-grid">${input('model.provider','提供方')}${input('model.name','模型名称')}${input('model.base_url','兼容接口地址')}${input('model.api_key_env','密钥的环境变量名称','text','填写变量名，实际密钥在运行端本机设置。')}${input('model.input_per_million','每百万输入 token / 元','number')}${input('model.cached_input_per_million','每百万缓存输入 token / 元','number')}${input('model.output_per_million','每百万输出 token / 元','number')}<div class="field">${flag('model.supports_images','支持图像输入')}</div></div><p class="note spaced">保存模型配置不会发起测试请求。费用价格由你按照实际模型填写。</p></div>`)}${card('工作空间',`<div class="card-body"><div class="form-grid">${input('console.title','控制台名称')}<div class="field wide"><label for="group-aliases">群显示别名</label><textarea id="group-aliases" data-bind="console.group_aliases" data-json="true">${h(JSON.stringify(state.config.console.group_aliases,null,2))}</textarea><small>填写标识到显示名的 JSON 对象，初始为空。</small></div></div></div>`)}</div>`;
  }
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
function jsonField(path,label,help='') {return `<div class="field wide"><label for="f-${h(path)}">${h(label)}</label><textarea class="json-input" id="f-${h(path)}" data-bind="${h(path)}" data-json="true">${h(JSON.stringify(get(path),null,2))}</textarea>${help?`<small>${h(help)}</small>`:''}</div>`;}
function readable(value) {return `<pre class="readable">${h(JSON.stringify(value,null,2))}</pre>`;}
function records(items,titleFn,bodyFn) {return items.map(r=>`<details class="record"><summary>${h(titleFn(r))}</summary><div class="record-body">${bodyFn(r)}</div></details>`).join('');}
function snapshotNote(data) {return `<p class="small muted">${data.ready?'最近同步 '+h(date(data.updated)):'运行端尚未提供记录'}</p>`;}
const originalSettings=renderers.settings;
renderers.settings=async()=>await originalSettings()+card('运行端与账号',`<div class="card-body"><div class="form-grid">${flag('runtime.enabled','允许运行')}
<div class="field"><label for="runtime-mode">运行模式</label><select id="runtime-mode" data-bind="runtime.mode"><option value="mock" ${get('runtime.mode')==='mock'?'selected':''}>模拟 · 禁止真实联网与发送</option><option value="live" ${get('runtime.mode')==='live'?'selected':''}>正式 · 按功能开关和预算执行</option></select></div>
${input('connections.owner_id','管理者 QQ 标识')}${input('connections.bot_id','机器人 QQ 标识')}${input('connections.provider_id','AstrBot 模型提供方 ID')}
${flag('model.pricing_confirmed','已核对模型价格')}${jsonField('connections.group_ids','允许接入的群','JSON 文本列表，初始为空。')}${jsonField('connections.private_user_ids','允许接入的私聊','管理者私聊自动包含在允许名单中。')}
${jsonField('model.extra_body','模型附加参数','兼容接口的可选参数；不填写凭据。')}${input('model.image_tokens_per_image','每张图片预留 token','number')}
</div><p class="note spaced">先在独立 AstrBot 管理面板配置自己的模型凭据与 OneBot 接入，再填写相同的提供方 ID、模型名和接口地址。此处不保存真实密钥。</p></div>`)+card('高级参数',`<div class="card-body"><div class="form-grid">${jsonField('role.aliases','角色别名')}${jsonField('role.attributes','角色属性')}${jsonField('role.topic_aliases','主题别名')}${jsonField('memory','记忆整理参数')}${jsonField('scheduled_command','定时平台指令','开启前填写 group_id、command 和 start/end 时间窗口。')}</div></div>`);
const originalFeatures=renderers.features;
renderers.features=async()=>await originalFeatures()+card('B站浏览策略',`<div class="card-body"><div class="form-grid">${flag('bilibili.automatic_enabled','自主选择浏览时段')}${flag('bilibili.mention_replies','读取并回复管理者的评论通知')}${input('bilibili.mention_uid','评论互动的 B站 UID')}${input('bilibili.like_probability','喜欢后点赞概率 / 0–1','number')}${input('bilibili.comment_probability','特别喜欢后评论概率 / 0–1','number')}${input('bilibili.frame_count','常规抽帧数 / 9 的倍数','number')}${input('bilibili.shared_frame_count','分享视频抽帧数 / 9 的倍数','number')}${input('bilibili.minimum_interval_seconds','浏览最小间隔 / 秒','number')}${input('bilibili.related_depth','相关推荐最大追看深度','number')}${input('bilibili.schedule_attempts','每日规划校验最大尝试次数','number')}${input('bilibili.schedule_retry_seconds','规划失败后重试间隔 / 秒','number')}</div><p class="note spaced">首页推荐、相关推荐、聊天引发的搜索、分享视频和评论通知共用同一预算。未知结果不会自动重发评论或重放模型调用。</p></div>`)+card('情绪与安排参数',`<div class="card-body"><div class="form-grid">${jsonField('emotion','情绪基线与恢复时间')}${jsonField('schedule','角色安排','week 为七天固定安排；routines 为日常安排；activity_templates 可自行添加。时区与地点均由你填写。')}</div></div>`);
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
 const views=records(dev.views||[],r=>r.topic,r=>`<p>${h(r.text)}</p><p>${h(r.state)}</p>${safeLink(r.source)}`);
 const questions=records(dev.questions||[],r=>r.question||r.topic,r=>`<p>${h(r.reason)}</p><p>状态：${h(r.state)}</p><p class="record-meta">${h(date(r.updated))}</p>`);
 const revisions=records(cognition.items||[],r=>r.topic||r.content?.slice(0,50)||'认知记录',r=>`<p>${h(r.content)}</p><p>${h(r.reason||'')}</p><p>确定程度：${h(r.certainty)} · ${h(r.state)}</p><p class="record-meta">${h(date(r.occurred))}</p>`);
 const events=records(milestones.events||[],r=>r.topic||r.content||'成长节点',r=>`<p>${h(r.content)}</p><p>${h(r.quote||'')}</p><p class="record-meta">${h(date(r.at))} · ${r.valid?'依据仍有效':'依据已变更'}</p>`);
 return `<div class="grid equal">${card('正在形成的看法',views||empty('没有有依据的看法。'))}${card('还想弄清的问题',questions||empty('没有待追查的问题。'))}</div><div class="grid equal spaced">${card('认知与修正',revisions||empty('还没有形成或修正的认知。'))}${card('成长节点',events||empty('还没有实际节点。'))}</div>`;
};
renderers.bilibili=async()=>{
 const [d,research]=await Promise.all([api('/api/core/bilibili'),api('/api/core/research')]);
 const data=d.data||{},s=data.status||{},stats=data.statistics||{},items=data.items||[];
 items.sort((a,b)=>Number(b.liked)-Number(a.liked)||b.created-a.created);
 const metrics=[['实际分析',stats.reviewed||0],['有字幕',items.filter(i=>i.subtitle_count).length],['有拼图',items.filter(i=>i.montage_count).length]];
 const phases={idle:'空闲',feed:'获取候选',reading:'读取片段',reflecting:'理解与记录',budget_or_pause:'额度不足或已暂停',complete:'已完成'};
 const status=`<div class="card-body"><div class="rule-line"><span>浏览阶段</span><span>${h(phases[s.phase]||s.phase||'尚未开始')}</span></div><div class="rule-line"><span>运行模式</span><span>${get('runtime.mode')==='mock'?'模拟':'正式'}</span></div><div class="rule-line"><span>自主浏览</span><span>${s.scheduled_enabled?'已允许':'未启用'}</span></div><div class="rule-line"><span>评论与点赞</span><span>${get('features.comments')?'评论开启':'评论关闭'} · ${get('features.likes')?'点赞开启':'点赞关闭'}</span></div><p class="small muted">费用见首页共用账本；未知用量保留预留费用。</p>${snapshotNote(d)}<button class="button secondary" data-action="bili-login" ${get('runtime.mode')!=='live'||!get('features.bilibili')?'disabled':''}>扫码登录自己的 B站</button><p class="small muted">仅正式模式且 B站功能开启时可扫码。账号只在本机确认保存。</p></div>`;
 const statistics=`<div class="card-body"><div class="mini-stats">${metrics.map(([name,value])=>`<div><strong>${value}</strong><small>${name}</small></div>`).join('')}</div>${['category','content_kind','ips','keywords'].map((k,i)=>`<div class="stat-group"><span>${['分区','内容种类','作品 / IP','关键词'][i]}</span><p>${(stats[k]||[]).slice(0,8).map(r=>`<span class="tag">${h(r.name)} · ${r.count}</span>`).join('')||'暂无记录'}</p></div>`).join('')}</div>`;
 const videos=items.map(r=>`<details class="record video-record" data-video="${h(r.bvid)}"><summary>${h(r.title)}</summary><div class="record-body video-detail">${empty('正在读取视频依据…')}</div></details>`).join('');
 const investigations=records(research.items||[],r=>r.topic,r=>`<div class="record-meta">${h(date(r.started))} · ${h(r.state)}</div><p>查了什么：${h(r.query)}</p><p>为什么查：${h(r.reason)}</p><p>${h(r.reflection||r.error||'尚未形成感想')}</p>`);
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
  const id=++state.generation;const body=await renderers[state.view]();if(id!==state.generation)return;
  $('#content').innerHTML=heading()+body;
  $$('nav a').forEach(a=>a.classList.toggle('active',a.dataset.view===state.view));
  connection();showBrand();
}
async function load() {
  const [meta,snap,overview]=await Promise.all([api('/api/session'),api('/api/config'),api('/api/overview')]);
  state.meta=meta;state.csrf=meta.csrf;state.revision=snap.revision;state.config=copy(snap.config);state.saved=copy(snap.config);state.overview=overview;state.dirty=false;
  state.view=Object.hasOwn(titles,location.hash.slice(1))?location.hash.slice(1):'overview';
  $('#login').hidden=true;await render();
}
async function preview() {
  try { collect();const data=await api('/api/config/preview',{revision:state.revision,config:state.config});
    if(!data.changes.length)return toast('配置没有变化');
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
  try { await api('/api/config/commit',{token:state.preview,key:$('#commit-key').value,confirm:$('#commit-confirm').checked});$('#preview').close();await load();toast('配置已保存，等待运行端确认应用'); }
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
load().catch(error=>{if(!state.csrf)$('#login').hidden=false;else toast(error.message);});
