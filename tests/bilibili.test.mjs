import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {allows} from '../agent_workbench/runtime_plugin/bilibili/runtime-policy.mjs';
import {postComment,decimal,protection,jsonResponse} from '../agent_workbench/runtime_plugin/bilibili/comment-wire.mjs';
import {resolveVideo} from '../agent_workbench/runtime_plugin/bilibili/resolve-video.mjs';
import {normalizeMention,normalizeReply} from '../agent_workbench/runtime_plugin/bilibili/owner-mentions.mjs';
import {createLocalLogin} from '../agent_workbench/runtime_plugin/bilibili/reader.mjs';
const json=value=>new Response(JSON.stringify(value),{headers:{'content-type':'application/json'}});
test('mock and independent write switches stop dispatch',()=>{
 const c={runtime:{mode:'mock',enabled:true},features:{bilibili:true,comments:true,likes:false}};
 assert.equal(allows(c,'read'),false);assert.equal(allows(c,'comment'),false);
 c.runtime.mode='live';assert.equal(allows(c,'comment'),true);assert.equal(allows(c,'like'),false);
 c.runtime.enabled=false;assert.equal(allows(c,'comment'),false);assert.equal(allows(c,'qr'),true);
});
test('late permission change prevents the POST',async()=>{
 let sent=0;const r=await postComment({},{fetchImpl:()=>{sent++;throw Error('unexpected')}},()=>false);
 assert.equal(r.submitted,false);assert.equal(sent,0);
});
test('submitted unknown remains distinct from rejection and visible result',async()=>{
 let sent=0;const r=await postComment({url:'https://example.invalid',headers:{}},{fetchImpl:()=>{sent++;throw Error('simulated timeout')}},()=>true);
 assert.equal(r.submitted,true);assert.equal(r.ok,false);assert.equal(r.reason,'submission_unknown');assert.equal(sent,1);
});
test('large receipt IDs are kept exact, unsafe numbers are rejected',async()=>{
 assert.equal(decimal(2**58),'');assert.equal(decimal('1234567890123456789'),'1234567890123456789');
 const r=await jsonResponse(new Response('{"code":0,"data":{"rpid":1234567890123456789}}'));
 assert.equal(r.data.rpid,'1234567890123456789');assert.ok(protection(412,0).seconds>0);
});
test('short links do not carry cookies and cannot redirect to arbitrary hosts',async()=>{
 let count=0;
 const r=await resolveVideo('https://b23.tv/fixture',{fetchImpl:async(url,options)=>{count++;assert.equal(options.headers.cookie,undefined);return new Response('',{status:302,headers:{location:'https://example.invalid/private'}})}});
 assert.equal(r.ok,false);assert.equal(count,1);
});
test('direct video resolves locally with no request',async()=>{
 const r=await resolveVideo('https://www.bilibili.com/video/BV0000000001/?extra=fixture',{fetchImpl:()=>{throw Error('network forbidden')}});
 assert.equal(r.bvid,'BV0000000001');
});
test('incoming replies retain the correct root and original reply target',()=>{
 const entry={id:'fixture',reply_time:1000,user:{mid:'101'},item:{type:'reply',business_id:1,uri:'https://www.bilibili.com/video/BV0000000001/',subject_id:'201',root_id:'301',source_id:'401',target_id:'501',source_content:'合成回复'}};
 const r=normalizeReply(entry);assert.equal(r.root_rpid,'301');assert.equal(r.parent_rpid,'401');assert.equal(r.reply_to_rpid,'501');
 assert.equal(normalizeMention({...entry,at_time:1000,item:{...entry.item,uri:'https://example.invalid/video/BV0000000001/'}}),null);
});
test('QR data stays in memory until the owner explicitly confirms save',async()=>{
 const folder=await mkdtemp(join(tmpdir(),'workbench-qr-test-'));let clock=1000000;
 const csrf='a'.repeat(32),cookie='simulation-only';
 const fetchImpl=async(input)=>{
  const url=new URL(input);
  if(url.pathname.endsWith('/generate'))return json({code:0,data:{url:'https://passport.bilibili.com/fixture',qrcode_key:'fixture-key'}});
  if(url.pathname.endsWith('/poll')){
   const headers=new Headers({'content-type':'application/json'});
   headers.append('set-cookie','SESSDATA='+cookie+'; Path=/');headers.append('set-cookie','bili_jct='+csrf+'; Path=/');
   return new Response(JSON.stringify({code:0,data:{code:0}}),{headers});
  }
  if(url.pathname==='/x/web-interface/nav')return json({code:0,data:{isLogin:true,mid:101,uname:'合成账号'}});
  if(url.pathname==='/x/frontend/finger/spi')return json({code:0,data:{b_3:'fixture-buvid'}});
  throw Error('Unexpected fake request: '+url.pathname);
 };
 try{
  const flow=createLocalLogin({stateDir:folder,fetchImpl,now:()=>clock});const start=await flow.start();assert.equal(start.ok,true);
  const status=await flow.poll(start.key);assert.equal(status.state,'confirmed');
  await assert.rejects(readFile(join(folder,'owner.json')));
  const saved=await flow.confirm(start.key);assert.equal(saved.ok,true);
  const local=JSON.parse(await readFile(join(folder,'owner.json'),'utf8'));assert.equal(local.account.mid,'101');assert.equal(local.csrf,csrf);
 }finally{await rm(folder,{recursive:true,force:true});}
});
