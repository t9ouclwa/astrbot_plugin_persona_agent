// Request/receipt separation informed by Alterssss/dsh-bili-whale, commit
// f1847ff9e1eca4fc27edadd41847fb3d9e6ec668. Reuse the MIT-licensed dsh-fish WBI helpers.
import {mixinKey,signQuery} from './reference/lib/bili.js';
export const API='https://api.bilibili.com';
export const UA='Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36';
export const decimal=value=>typeof value==='string'&&/^[1-9][0-9]{0,19}$/.test(value)?value:
 typeof value==='number'&&Number.isSafeInteger(value)&&value>0?String(value):'';
const BVID=/^BV[A-Za-z0-9]{10}$/;
export function headers(env={},bvid='',authenticated=true){
 const h={'user-agent':UA,referer:BVID.test(bvid)?'https://www.bilibili.com/video/'+bvid+'/':'https://www.bilibili.com/'};
 if(authenticated&&env.cookie)h.cookie=env.cookie;
 return h;
}
export async function jsonResponse(response){
 if(typeof response.text!=='function')return response.json();
 return JSON.parse(await response.text(),(_key,value,context)=>
  typeof value==='number'&&Number.isInteger(value)&&!Number.isSafeInteger(value)&&/^-?\d+$/.test(context?.source??'')?context.source:value);
}
export async function get(path,params,env={},bvid='',authenticated=true){
 const url=new URL(path,API);
 if(url.origin!==API||!path.startsWith('/x/'))throw Error('invalid_api');
 for(const [key,value] of Object.entries(params))url.searchParams.set(key,String(value));
 const response=await (env.fetchImpl??fetch)(url,{headers:headers(env,bvid,authenticated),redirect:'error',signal:AbortSignal.timeout(env.timeout??10000)});
 const body=await jsonResponse(response).catch(()=>({code:'invalid_json'}));
 return {...body,http_status:response.status,ok_http:response.ok};
}
export function protection(http,code){
 if([412,429].includes(http)||[-412,-352,-799,-509,-10403,10031,12051].includes(Number(code)))return {reason:'rate_limited',seconds:900,human:false};
 if([-101,-102,-105,-111,12015].includes(Number(code)))return {reason:'login_or_verification_required',seconds:86400,human:true};
 return null;
}
function cookieForWrite(env){
 if(!/^[a-f0-9]{32}$/i.test(env.csrf??''))throw Error('invalid_csrf');
 const pairs=new Map();
 for(const raw of String(env.cookie??'').split(';')){
  const index=raw.indexOf('=');if(index<1)continue;
  const name=raw.slice(0,index).trim(),value=raw.slice(index+1).trim();
  if(!/^[A-Za-z0-9_]+$/.test(name)||/[\r\n]/.test(value))throw Error('invalid_cookie');
  if(pairs.has(name)&&pairs.get(name)!==value)throw Error('conflicting_cookie');
  pairs.set(name,value);
 }
 if(!pairs.get('SESSDATA'))throw Error('login_required');
 if(pairs.has('bili_jct')&&pairs.get('bili_jct')!==env.csrf)throw Error('csrf_mismatch');
 pairs.set('bili_jct',env.csrf);
 return [...pairs].map(([key,value])=>key+'='+value).join('; ');
}
export async function prepareComment({bvid,aid,message,root='',parent='',at_name_to_mid=''},env){
 if(!BVID.test(bvid)||!decimal(aid)||typeof message!=='string'||!message.trim()||message.length>1000||
   (root&&!decimal(root))||(parent&&!decimal(parent))||!!root!==!!parent)throw Error('invalid_comment');
 const cookie=cookieForWrite(env);
 const nav=await get('/x/web-interface/nav',{},env,bvid);
 if(!nav.ok_http||nav.code!==0||!nav.data?.isLogin||!decimal(nav.data.mid))throw Error('login_required');
 const account_uid=decimal(nav.data.mid);
 if(env.expectedUid&&env.expectedUid!==account_uid)throw Error('account_changed');
 const key=url=>{try{return /^([a-f0-9]{32})\./i.exec(new URL(url).pathname.split('/').at(-1))?.[1]??''}catch{return ''}};
 const img=key(nav.data.wbi_img?.img_url),sub=key(nav.data.wbi_img?.sub_url);
 if(!img||!sub)throw Error('signing_unavailable');
 const params={oid:aid,type:'1',message,plat:'1',csrf:env.csrf};
 if(root){params.root=root;params.parent=parent}
 if(at_name_to_mid)params.at_name_to_mid=at_name_to_mid;
 const signed=new URLSearchParams(signQuery(params,mixinKey(img,sub),Math.floor((env.now?.()??Date.now())/1000)));
 const url=new URL('/x/v2/reply/add',API);url.searchParams.set('w_rid',signed.get('w_rid'));url.searchParams.set('wts',signed.get('wts'));
 return {url,body:new URLSearchParams(params),headers:{...headers({...env,cookie},bvid),origin:'https://www.bilibili.com','content-type':'application/x-www-form-urlencoded'},account_uid};
}
export async function postComment(prepared,env,guard){
 try{if(typeof guard!=='function'||!await guard())return {ok:false,submitted:false,reason:'paused_or_changed'}}
 catch{return {ok:false,submitted:false,reason:'pre_submit_check_failed'}}
 let response,body;
 try{
  response=await (env.fetchImpl??fetch)(prepared.url,{method:'POST',redirect:'error',signal:AbortSignal.timeout(12000),headers:prepared.headers,body:prepared.body});
  body=await jsonResponse(response);
 }catch{return {ok:false,submitted:true,reason:'submission_unknown',transport:{signed:true}}}
 const control=protection(response.status,body.code),rpid=decimal(body.data?.rpid_str??body.data?.rpid);
 const transport={signed:true,http_status:response.status,api_code:body.code,account_uid:prepared.account_uid,...(control?{protection:control}:{})};
 if(!response.ok||body.code!==0||!rpid)return {ok:false,submitted:true,reason:control?.reason??'submission_unconfirmed',code:body.code,transport};
 return {ok:true,submitted:true,rpid,account_uid:prepared.account_uid,transport};
}
export async function observeComment(job,rpid,env){
 if(!BVID.test(job.bvid)||!decimal(job.aid)||!decimal(rpid))return {ok:false,visibility:'unknown'};
 const detail={public_observed:false,login_observed:false,evidence:[],checked_at:Date.now()/1000};
 const deadline=Date.now()+20000;
 try{
  const nav=await get('/x/web-interface/nav',{},env,job.bvid);
  const author=decimal(nav.data?.mid);
  if(!nav.ok_http||nav.code!==0||!nav.data?.isLogin||!author||(job.bot_uid&&job.bot_uid!==author))throw Error('account_changed');
  async function scan(path,params,authenticated){
   for(let page=1;page<=3&&Date.now()<deadline;page++){
    const result=await get(path,{...params,pn:page,ps:20},{...env,timeout:Math.max(1,Math.min(8000,deadline-Date.now()))},job.bvid,authenticated);
    detail.evidence.push({authenticated,http_status:result.http_status,api_code:result.code});
    if(protection(result.http_status,result.code))throw Error('read_protected');
    if(!result.ok_http||result.code!==0)return;
    const data=result.data??{};const visit=(node,depth=0)=>{
     if(!node||typeof node!=='object'||depth>5)return;
     if(decimal(node.rpid_str??node.rpid)===rpid&&decimal(node.member?.mid??node.mid)===author){
      detail[authenticated?'login_observed':'public_observed']=authenticated||node.state===undefined||Number(node.state)===0;
      if(node.state!==undefined)detail[authenticated?'login_comment_state':'public_comment_state']=node.state;
     }
     for(const key of ['root','replies','top_replies','upper','top'])for(const child of Array.isArray(node[key])?node[key]:[node[key]])visit(child,depth+1);
    };visit(data);
    if(detail[authenticated?'login_observed':'public_observed']||(data.replies??[]).length<20)return;
   }
  }
  const root=job.root_rpid||rpid;
  await scan('/x/v2/reply/reply',{type:1,oid:job.aid,root},false);
  if(!detail.public_observed&&!job.root_rpid&&Date.now()<deadline)await scan('/x/v2/reply',{type:1,oid:job.aid,sort:2},false);
  if(!detail.public_observed&&Date.now()<deadline)await scan('/x/v2/reply/reply',{type:1,oid:job.aid,root},true);
  return {ok:true,visibility:detail.public_observed?'public':detail.login_observed?'login_only_observed':'unknown',detail};
 }catch(error){return {ok:false,visibility:detail.public_observed?'public':detail.login_observed?'login_only_observed':'unknown',detail:{...detail,read_error:error.message==='account_changed'?'account_changed':'read_unavailable'}}}
}
