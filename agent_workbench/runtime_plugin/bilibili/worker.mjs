import {requirePolicy,policy} from './runtime-policy.mjs';
import {downloadMedia} from './media-reader.mjs';
import {listOwnerMentions,listOwnerReplies,verifyOwnerMention,replyToOwnerMention,replyVisibility} from './owner-mentions.mjs';
import {resolveVideo} from './resolve-video.mjs';
import {observeComment} from './comment-wire.mjs';
import { createInterface } from 'node:readline';
import { readFile, open } from 'node:fs/promises';
import { join } from 'node:path';
import { createClient } from './reference/lib/bili.js';
import { targetAccount, sendMention } from './comments.mjs';
import { createLocalLogin, createReader } from './reader.mjs';

const [mode, dir, value, destination, commentText] = process.argv.slice(2);
const readAccount = async () => JSON.parse(await readFile(join(dir, 'owner.json'), 'utf8'));

async function commentGate(kind,target,text,cookie,csrf){
 const {DatabaseSync}=await import('node:sqlite');
 requirePolicy(dir,kind);
 const configured=policy(dir);
 if(configured.bilibili.mention_uid!==String(kind==='comment'?target.uid:target.sender_uid))return false;
 const current=await readAccount();
 if(current.cookie!==cookie||current.csrf!==csrf)return false;
 const db=new DatabaseSync(join(dir,'..','bilibili.sqlite3'),{readOnly:true});
 try{
  const blocked=db.prepare('SELECT blocked_until,human_required FROM bilibili_comment_transport WHERE id=1').get();
  if(!blocked||blocked.human_required||blocked.blocked_until>Date.now()/1000)return false;
  const settings=db.prepare('SELECT mention_replies,mention_uid,comments FROM bilibili_settings').get();
  if(kind==='comment'){
   const saved=db.prepare('SELECT * FROM bilibili_comments WHERE bvid=?').get(target.bvid);
   return !!(settings?.comments&&settings.mention_uid===target.uid&&saved?.state==='pending'&&saved.uid===target.uid&&saved.text===text&&Date.now()/1000-saved.created<86400);
  }
  const saved=db.prepare('SELECT * FROM bilibili_mention_jobs WHERE notification_id=?').get(target.notification_id);
  return !!(settings?.mention_replies&&settings.mention_uid===target.sender_uid&&saved?.state==='posting'&&saved.reply_text===text&&
   ['bot_uid','sender_uid','aid','root_rpid','parent_rpid','bvid','source_text'].every(k=>saved[k]===target[k])&&
   ['notification_kind','reply_to_rpid','reply_to_text'].every(k=>(saved[k]??(k==='notification_kind'?'mention':''))===(target[k]??(k==='notification_kind'?'mention':'')))&&Date.now()/1000-saved.source_at<86400);
 }finally{db.close()}
}
async function noteCommentTransport(result){
 const protection=result.transport?.protection;if(!protection)return;
 const {DatabaseSync}=await import('node:sqlite');
 const db=new DatabaseSync(join(dir,'..','bilibili.sqlite3'));
 try{
  db.exec('PRAGMA busy_timeout=5000');
  db.prepare('UPDATE bilibili_comment_transport SET blocked_until=max(blocked_until,?),human_required=max(human_required,?),reason=?,http_status=?,api_code=?,updated=? WHERE id=1')
   .run(Date.now()/1000+protection.seconds,Number(protection.human),protection.reason,result.transport.http_status,String(result.transport.api_code??''),Date.now()/1000);
 }finally{db.close()}
}
async function commentPause(){
 const {DatabaseSync}=await import('node:sqlite');
 const db=new DatabaseSync(join(dir,'..','bilibili.sqlite3'),{readOnly:true});
 try{
  const state=db.prepare('SELECT blocked_until,human_required,reason FROM bilibili_comment_transport WHERE id=1').get();
  return state&&(state.human_required||state.blocked_until>Date.now()/1000)?state:null;
 }finally{db.close()}
}

async function main() {
  requirePolicy(dir,mode);
  if (mode === 'qr') {
    const qr = createLocalLogin({ stateDir: dir });
    for await (const line of createInterface({ input: process.stdin })) {
      const { action, key } = JSON.parse(line);
      requirePolicy(dir,'qr');
      const result = action === 'start' ? await qr.start() :
        action === 'poll' ? await qr.poll(key) :
        action === 'confirm' ? await qr.confirm(key) : { ok: false };
      process.stdout.write(JSON.stringify(result) + '\n');
    }
    return;
  }
  if (mode === 'resolve') {process.stdout.write(JSON.stringify(await resolveVideo(value))+'\n');return;}
  const { cookie, csrf } = await readAccount();
  if(['comment','mention_reply'].includes(mode)){
    const pause=await commentPause();
    if(pause){process.stdout.write(JSON.stringify({ok:false,submitted:false,reason:pause.reason||'comment_transport_paused'})+'\n');return;}
  }
  const reader = createReader({ cookie });
  const client = createClient({ cookie });
  let result;
  if (mode === 'mentions') {
    result=await listOwnerMentions(value,destination||'',{cookie,csrf});
  } else if (mode === 'replies') {
    result=await listOwnerReplies(value,destination||'',{cookie,csrf});
  } else if (['mention_check','mention_reply','mention_visibility'].includes(mode)) {
    const job=JSON.parse(value),env={cookie,csrf};
    if(mode==='mention_check')result=await verifyOwnerMention(job,env);
    else if(mode==='mention_visibility')result=await replyVisibility(job,destination,env);
    else {
      env.canSubmit=(target,text)=>commentGate('mention_reply',target,text,cookie,csrf);
      result=await replyToOwnerMention(job,destination,env);
    }
  } else if(mode==='comment_visibility') {
    const target=JSON.parse(value);result=await observeComment(target,target.rpid,{cookie,csrf});
  } else if (mode === 'homepage' || mode === 'popular' || mode === 'ranking') {
    result = await reader.discover(mode, {page: Number(value) || 1});
  } else if (mode === 'related') {
    result = await reader.discover('related', {bvid:value,limit:6});
  } else if (mode === 'search') {
    result = await reader.discover('search', {query:value});
  } else if (mode === 'read_info') {
    const detail=await client.view(value);result=detail.ok?{ok:true,video:{bvid:detail.data.bvid,title:detail.data.title,creator:detail.data.up,category:detail.data.tname}}:{ok:false};
  } else if (mode==='read_audio' && /^BV[a-zA-Z0-9]{10}$/.test(value) && destination) {
    const detail=await client.view(value);
    result=detail.ok?await downloadMedia({cookie,bvid:value,cid:detail.data.cid,output:destination,audio:true}):{ok:false};
  } else if (['read','read_full_text'].includes(mode) && /^BV[a-zA-Z0-9]{10}$/.test(value)) {
    result = await reader.read(value);
    if (mode==='read' && result.ok && destination) {
      const detail = await client.view(value);
      const mediaResult=detail.data?.cid?await downloadMedia({cookie,bvid:value,cid:detail.data.cid,output:destination}).catch(()=>({ok:false})):{ok:false};
      result.media=mediaResult.ok;result.media_info=mediaResult;
    }
  } else if (mode === 'target') {
    result = {ok:true,account:await targetAccount(value,{cookie})};
  } else if (mode === 'comment') {
    result = await sendMention(value,destination,commentText,{cookie,csrf,canSubmit:(target,text)=>commentGate('comment',target,text,cookie,csrf)});
  } else if (mode === 'like' && /^BV[a-zA-Z0-9]{10}$/.test(value) && /^[a-f0-9]{32}$/i.test(csrf ?? '')) {
    requirePolicy(dir,'like');
    const {DatabaseSync}=await import('node:sqlite');
    const audit=new DatabaseSync(join(dir,'..','bilibili.sqlite3'),{readOnly:true});
    let pending;try{pending=audit.prepare('SELECT like_state FROM bilibili_experiences WHERE bvid=?').get(value)?.like_state==='pending';}finally{audit.close()}
    if(!pending)throw Error('like_not_reserved');
    const response = await fetch('https://api.bilibili.com/x/web-interface/archive/like', {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(10000),
      headers: { cookie: cookie + '; bili_jct=' + csrf, referer: 'https://www.bilibili.com/video/' + value,
        'content-type': 'application/x-www-form-urlencoded', 'user-agent': 'Mozilla/5.0' },
      body: new URLSearchParams({ bvid: value, like: '1', csrf }),
    });
    result = { ok: response.ok && (await response.json()).code === 0 };
  } else {
    result = { ok: false };
  }
  if(['comment','mention_reply'].includes(mode))try{await noteCommentTransport(result)}catch{result.transport_audit_error=true}
  process.stdout.write(JSON.stringify(result) + '\n');
}
main().catch(() => {
  process.stdout.write(JSON.stringify({ok:false,reason:'bilibili_unavailable'}) + '\n');
  process.exitCode = 1;
});
