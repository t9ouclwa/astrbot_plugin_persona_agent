// Pure display helpers. No persona defaults, network requests or mutations.
export const escapeHtml=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const h=escapeHtml;
const date=value=>value?new Date(value*1000).toLocaleString('zh-CN',{hour12:false}):'时间未记录';
const note=text=>`<p class="small muted">${h(text)}</p>`;
const empty=text=>`<div class="empty">${h(text)}</div>`;

export function safeLink(value,label='打开来源'){
 try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)?`<a href="${h(u.href)}" target="_blank" rel="noopener noreferrer">${h(label)} ↗</a>`:''}catch{return ''}
}
export function fold(title,body,count=''){
 return `<details class="record record-category"><summary><span>${h(title)}</span>${count?`<small>${h(count)}</small>`:''}</summary><div class="category-body">${body}</div></details>`;
}
export function categories(groups,render,emptyText='还没有实际记录。'){
 const buckets=new Map();
 for(const group of groups||[]){const name=group.category||'其他主题';if(!buckets.has(name))buckets.set(name,[]);buckets.get(name).push(group)}
 return [...buckets].sort((a,b)=>Number(a[0]==='其他主题')-Number(b[0]==='其他主题')).map(([name,rows])=>fold(name,rows.map(render).join(''),`${rows.length} 个主题`)).join('')||empty(emptyText);
}
function topic(group,body,countLabel='条记录',extraClass=''){
 return `<details class="record topic-group ${extraClass}" data-topic="${h(group.key)}"><summary><span>${h(group.topic)}</span><small>${group.count?`${h(group.count)} ${h(countLabel)}`:'当前记录'}</small></summary><div class="topic-body">${group.aliases?.length>1?note('已合并名称：'+group.aliases.join('、')):''}${body}</div></details>`;
}
export function interestTopics(groups){
 return categories(groups,group=>topic(group,(group.records||[]).map(row=>`<details class="record topic-entry"><summary>${h(date(row.updated))}</summary><div class="record-body"><p>${h(row.reason)}</p>${safeLink(row.source)||note(row.source||'来源未记录')}</div></details>`).join('')),'还没有实际产生的兴趣。');
}
export function growthTopics(view){
 const labels={interest:'兴趣记录',view:'当时的想法'};
 return categories(view?.topics,group=>{
  const current=(group.interests||[]).map(row=>`<p><span class="badge">${h(row.label)}</span> · ${h(row.positive_visits||0)} 次继续了解</p>${note(row.experience||'')}`).join('');
  const views=(group.views||[]).map(row=>`<p>${h(row.text)}</p>${note(row.state||'')}`).join('');
  const questions=(group.questions||[]).map(row=>fold(row.question||row.topic,`<p>${h(row.reason)}</p>${note(row.state||'')}`)).join('');
  const history=(group.records||[]).map(row=>fold(`${date(row.updated)} · ${labels[row.kind]||'后续记录'}`,`<p>${h(row.content)}</p>${safeLink(row.url)}${note(row.active?'来源记录仍保留':'已停用的历史记录')}`)).join('');
  return topic(group,current+views+questions+(history?note('了解与变化 · 按时间排列')+history:''));
 },'还没有有来源的兴趣或看法。')+(view?.archived_count?note(`${view.archived_count} 条停用或明确降温记录已移出主列表，原记录仍保留。`):'');
}
export function imageTopics(view,{bridge=false}={}){
 return note(`${view?.saved_images||0} 张已保存图片，按主题收纳。`)+categories(view?.images,group=>topic(group,`<div class="discovery-gallery">${group.records.map(row=>{
  const url='/api/core/gallery?id='+encodeURIComponent(row.id);
  return `<article class="discovery-card"><img ${bridge?'data-gallery':'src'}="${h(url)}" loading="lazy" alt="${h(row.caption||'收藏图片')}"><h3>${h(row.caption||'收藏图片')}</h3><p>${h(row.reason)}</p>${note(date(row.created))}${safeLink(row.page_url)}</article>`;
 }).join('')}</div>`,'张图片','gallery-topic'),'还没有保存成功的图片。');
}
export function researchTopics(data){
 const byId=new Map((data?.items||[]).map(row=>[row.id,row]));
 const labels={running:'正在查找',complete:'已查阅',reused:'查阅了已有资料',empty:'未取得可靠内容',skipped:'没有继续查阅',failed:'这次未完成',cancelled:'已取消',interrupted:'已中断',collected:'收藏了图片'};
 return categories(data?.topics,group=>topic(group,group.run_ids.map(id=>byId.get(id)).filter(Boolean).map(row=>fold(`${date(row.started)} · ${labels[row.state]||row.state}`,`<p>查了什么：${h(row.query)}</p><p>为什么查：${h(row.reason)}</p><p>${h(row.reflection||row.error||'尚未形成感想')}</p>`)).join(''),'次查阅'),'还没有实际追查的主题。')+(data?.archived_count?note(`${data.archived_count} 条明确降温的查阅记录已收起，原记录仍保留。`):'');
}
export function videoGroups(view,items,renderVideo){
 const byId=new Map(items.map(row=>[row.bvid,row]));
 const liked=(view?.categories||[]).map(group=>fold(group.category,group.bvids.map(id=>byId.get(id)).filter(Boolean).map(renderVideo).join(''),`${group.count} 条视频`)).join('')||empty('还没有明确感兴趣的视频。');
 const other=(view?.other_bvids||[]).map(id=>byId.get(id)).filter(Boolean);
 const archive=(view?.archived||[]).map(row=>`<li>${safeLink('https://www.bilibili.com/video/'+encodeURIComponent(row.bvid),row.title)}<small>¥ ${(Number(row.cost||0)/1000000).toFixed(4)}</small></li>`).join('');
 return liked+(other.length?fold('兴趣未确认或待完成',other.map(renderVideo).join(''),`${other.length} 条`):'')+(archive?fold('不感兴趣的浏览',note('仅保留标题和费用索引；视频依据与账本未删除。')+`<ul class="archive-index">${archive}</ul>`,`${view.archived_count} 条 · 已收起`):'');
}
