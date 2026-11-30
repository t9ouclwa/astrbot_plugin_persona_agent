// Read incoming owner mentions and reply only to the verified original comment.
import {get,prepareComment,postComment,observeComment} from './comment-wire.mjs';
const BVID=/^BV[A-Za-z0-9]{10}$/;
const ID=/^[1-9][0-9]{0,19}$/;
const id=value=>typeof value==='string'&&ID.test(value)?value:
  typeof value==='number'&&Number.isSafeInteger(value)&&value>0?String(value):'';

async function api(path,params,env,post=false,authenticated=true){
 if(post)throw Error('invalid_write');
 const result=await get(path,params,env,'',authenticated);
 return result.ok_http?result:{...result,code:'HTTP_'+result.http_status};
}

export function normalizeMention(entry){
 const item=entry?.item??{},sender=id(entry?.user?.mid);
 if(item.type!=='reply'||!sender||item.hide_reply_button===true)return null;
 let native=null,url;
 try{if(item.native_uri)native=new URL(item.native_uri);url=new URL(item.uri)}catch{return null}
 if((native&&(native.protocol!=='bilibili:'||native.hostname!=='video'))||
    (item.business_id!=null&&Number(item.business_id)!==1)||
    url.protocol!=='https:'||!['www.bilibili.com','m.bilibili.com','bilibili.com'].includes(url.hostname)||
    url.username||url.password||url.port||!/^\/video\/(?:BV[A-Za-z0-9]{10}|av[1-9][0-9]*)(?:\/|$)/.test(url.pathname))return null;
 const aid=id(item.subject_id),nativeAid=native?id(native.pathname.replace(/^\//,'')):'';
 if(!aid||(native&&nativeAid!==aid))return null;
 const nativeRoot=native?id(native.searchParams.get('comment_root_id')):'',nativeParent=native?id(native.searchParams.get('comment_secondary_id')):'';
 const declaredRoot=id(item.root_id),declaredParent=id(item.source_id);
 if((nativeRoot&&declaredRoot&&nativeRoot!==declaredRoot)||(nativeParent&&declaredParent&&nativeParent!==declaredParent))return null;
 const parent=declaredParent||nativeParent||nativeRoot;
 const root=declaredRoot||nativeRoot||parent;
 const at=Number(entry.at_time),notification=String(entry.id??'');
 if(!root||!parent||!Number.isFinite(at)||at<=0||!/^\w[\w-]{0,79}$/.test(notification))return null;
 const bvid=(/^\/video\/(BV[A-Za-z0-9]{10})(?:\/|$)/.exec(url.pathname)??[])[1]??'';
 return {notification_id:notification,sender_uid:sender,aid,root_rpid:root,parent_rpid:parent,
  bvid,source_at:at,source_text:String(item.source_content??'').slice(0,4096),title:String(item.title??'').slice(0,200)};
}

export function normalizeReply(entry){
 const item=normalizeMention({...entry,at_time:entry?.reply_time});
 const target=id(entry?.item?.target_id);
 if(!item||!target||target===item.parent_rpid)return null;
 return {...item,notification_id:'reply-'+item.notification_id,notification_kind:'reply',reply_to_rpid:target};
}

async function account(env){
 const result=await api('/x/web-interface/nav',{},env),data=result.data;
 return result.code===0&&data?.isLogin&&id(data.mid)?{uid:id(data.mid),name:String(data.uname??'').slice(0,100)}:null;
}

export async function listOwnerMentions(owner,cursor,env){
 let params={};
 if(cursor&&cursor!==1){
  try{const value=typeof cursor==='string'?JSON.parse(cursor):cursor;
   if(!id(value.id)||!Number.isSafeInteger(value.at_time)||value.at_time<=0)throw Error('cursor');
   params={id:id(value.id),at_time:value.at_time};
  }catch{return {ok:false,reason:'invalid_request'}}
 }
 if(!id(owner))return {ok:false,reason:'invalid_request'};
 const me=await account(env);
 if(!me)return {ok:false,reason:'login_required'};
 if(me.uid===owner)return {ok:false,reason:'same_account'};
 const result=await api('/x/msgfeed/at',params,env);
 if(result.code!==0)return {ok:false,reason:'mention_read_failed',code:result.code};
 const raw=Array.isArray(result.data?.items)?result.data.items:[],items=[];
 for(const entry of raw){
  if(id(entry?.user?.mid)!==owner)continue;
  const item=normalizeMention(entry);
  if(!item)continue;
  if(!item.bvid){
   const video=await api('/x/web-interface/view',{aid:item.aid},env);
   if(video.code!==0||!BVID.test(video.data?.bvid??''))continue;
   item.bvid=video.data.bvid;
  }
  items.push({...item,bot_uid:me.uid});
 }
 const next=result.data?.cursor;
 const continuation=next&&!next.is_end&&id(next.id)&&Number.isSafeInteger(next.time)&&next.time>0?{id:id(next.id),at_time:next.time}:null;
 return {ok:true,account:me,items,cursor:continuation,has_more:!!continuation,
  oldest_at:raw.length?Math.min(...raw.map(r=>Number(r.at_time)||0)):0};
}

export async function listOwnerReplies(owner,cursor,env){
 let params={};
 if(cursor){
  try{const v=typeof cursor==='string'?JSON.parse(cursor):cursor;
   if(!id(v.id)||!Number.isSafeInteger(v.reply_time)||v.reply_time<=0)throw Error('cursor');
   params={id:id(v.id),reply_time:v.reply_time};
  }catch{return {ok:false,reason:'invalid_request'}}
 }
 if(!id(owner))return {ok:false,reason:'invalid_request'};
 const me=await account(env);
 if(!me)return {ok:false,reason:'login_required'};
 if(me.uid===owner)return {ok:false,reason:'same_account'};
 const result=await api('/x/msgfeed/reply',params,env);
 if(result.code!==0)return {ok:false,reason:'reply_read_failed',code:result.code};
 const raw=Array.isArray(result.data?.items)?result.data.items:[],items=[];
 for(const entry of raw){
  if(id(entry?.user?.mid)!==owner)continue;
  const item=normalizeReply(entry);if(!item)continue;
  if(!item.bvid){const v=await api('/x/web-interface/view',{aid:item.aid},env);if(v.code!==0||!BVID.test(v.data?.bvid??''))continue;item.bvid=v.data.bvid}
  items.push({...item,bot_uid:me.uid});
 }
 const next=result.data?.cursor;
 const continuation=next&&!next.is_end&&id(next.id)&&Number.isSafeInteger(next.time)&&next.time>0?{id:id(next.id),reply_time:next.time}:null;
 return {ok:true,account:me,items,cursor:continuation,has_more:!!continuation,oldest_at:raw.length?Math.min(...raw.map(r=>Number(r.reply_time)||0)):0};
}

function validTarget(job){
 return job&&BVID.test(job.bvid)&&['aid','root_rpid','parent_rpid','sender_uid','bot_uid'].every(k=>!!id(job[k]))&&job.sender_uid!==job.bot_uid&&['mention','reply'].includes(job.notification_kind??'mention')&&(job.notification_kind!=='reply'||!!id(job.reply_to_rpid));
}

export async function verifyOwnerMention(job,env){
 if(!validTarget(job))return {ok:false,reason:'invalid_target'};
 const me=await account(env);
 if(!me||me.uid!==job.bot_uid)return {ok:false,reason:'account_changed'};
 const video=await api('/x/web-interface/view',{bvid:job.bvid},env);
 if(video.code!==0||id(video.data?.aid)!==job.aid)return {ok:false,reason:'video_mismatch'};
 let target=null,repliedTo=null;
 for(let page=1;page<=5;page++){
  const result=await api('/x/v2/reply/reply',{type:1,oid:job.aid,root:job.root_rpid,pn:page,ps:20},env);
  if(result.code!==0||id(result.data?.root?.rpid_str??result.data?.root?.rpid)!==job.root_rpid)return {ok:false,reason:'comment_unavailable'};
  const root=result.data.root,replies=Array.isArray(result.data.replies)?result.data.replies:[];
  target=(job.parent_rpid===job.root_rpid?root:replies.find(r=>id(r.rpid_str??r.rpid)===job.parent_rpid))??target;
  repliedTo=[root,...replies].find(r=>id(r.rpid_str??r.rpid)===job.reply_to_rpid)??repliedTo;
  if((target&&(job.notification_kind!=='reply'||repliedTo))||replies.length<20)break;
 }
 if(!target||id(target.member?.mid??target.mid)!==job.sender_uid)return {ok:false,reason:'sender_unverified'};
 if(job.notification_kind==='reply'){
  if(!repliedTo||id(repliedTo.member?.mid??repliedTo.mid)!==job.bot_uid||id(target.parent_str??target.parent)!==job.reply_to_rpid||id(target.root_str??target.root)!==job.root_rpid)return {ok:false,reason:'not_a_reply_to_bot'};
 }else if(!(target.content?.members??[]).some(m=>id(m.mid)===job.bot_uid))return {ok:false,reason:'not_a_real_mention'};
 const text=String(target.content?.message??'').trim();
 if(!text||text.length>4096)return {ok:false,reason:'invalid_comment'};
 const previous=job.notification_kind==='reply'?String(repliedTo.content?.message??'').trim():'';
 if(job.notification_kind==='reply'&&(!previous||previous.length>4096))return {ok:false,reason:'invalid_parent_comment'};
 return {ok:true,source_text:text,reply_to_text:previous,title:String(video.data.title??'').slice(0,200),
  video:{bvid:job.bvid,title:String(video.data.title??'').slice(0,200),creator:String(video.data.owner?.name??'').slice(0,100)}};
}

export async function replyToOwnerMention(job,text,env){
 if(typeof text!=='string'||text.trim().length<4||text.length>180||/@|https?:\/\/|[\r\n]/i.test(text)||!/^[a-f0-9]{32}$/i.test(env.csrf??''))return {ok:false,submitted:false,reason:'invalid_reply'};
 const checked=await verifyOwnerMention(job,env);
 if(!checked.ok)return {...checked,submitted:false};
 if(checked.source_text!==job.source_text||(job.notification_kind==='reply'&&checked.reply_to_text!==job.reply_to_text))return {ok:false,submitted:false,reason:'comment_changed'};
 let prepared;
 try{prepared=await prepareComment({bvid:job.bvid,aid:job.aid,message:text,root:job.root_rpid,parent:job.parent_rpid},{...env,expectedUid:job.bot_uid})}
 catch(error){return {ok:false,submitted:false,reason:['csrf_mismatch','account_changed','signing_unavailable','login_required'].includes(error.message)?error.message:'request_preparation_failed'}}
 return postComment(prepared,env,()=>typeof env.canSubmit==='function'&&env.canSubmit(job,text));
}

export async function replyVisibility(job,rpid,env){
 if(!validTarget(job)||!id(rpid))return {ok:false,visibility:'unknown'};
 return observeComment(job,rpid,env);
}
