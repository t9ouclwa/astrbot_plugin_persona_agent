import {decimal,get,prepareComment,postComment} from './comment-wire.mjs';

export async function targetAccount(uid,env={}){
 if(!decimal(uid))return null;
 const body=await get('/x/web-interface/card',{mid:uid},env);
 const card=body.data?.card;
 if(!body.ok_http||body.code!==0||decimal(card?.mid)!==uid||typeof card.name!=='string'||!card.name.trim()||/[@\r\n]/.test(card.name))return null;
 return {uid,name:card.name};
}

export async function sendMention(bvid,uid,text,env={}){
 if(!/^BV[A-Za-z0-9]{10}$/.test(bvid)||!decimal(uid)||!Number.isSafeInteger(Number(uid))||
  !/^[a-f0-9]{32}$/i.test(env.csrf??'')||typeof text!=='string'||text.length<8||text.length>180||/@|https?:\/\//i.test(text))return {ok:false,submitted:false,reason:'invalid_request'};
 const target=await targetAccount(uid,env);
 if(!target)return {ok:false,submitted:false,reason:'target_unverified'};
 const detail=await get('/x/web-interface/view',{bvid},env,bvid);
 const aid=decimal(detail.data?.aid);
 if(!detail.ok_http||detail.code!==0||detail.data?.bvid!==bvid||!aid)return {ok:false,submitted:false,reason:'video_unverified'};
 const message=text.trim()+' @'+target.name+' ';
 let prepared;
 try{prepared=await prepareComment({bvid,aid,message,at_name_to_mid:JSON.stringify({[target.name]:Number(uid)})},env)}
 catch(error){return {ok:false,submitted:false,reason:['csrf_mismatch','account_changed','signing_unavailable','login_required'].includes(error.message)?error.message:'request_preparation_failed'}}
 if(prepared.account_uid===uid)return {ok:false,submitted:false,reason:'same_account'};
 const result=await postComment(prepared,env,()=>typeof env.canSubmit==='function'&&env.canSubmit({bvid,uid},text.trim()));
 return {...result,aid,target_name:target.name,message:message.trim()};
}
