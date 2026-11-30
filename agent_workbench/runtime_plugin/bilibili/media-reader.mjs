// Public media only. Session cookies go to the Bilibili API, never to a CDN.
import {open,rename,rm} from 'node:fs/promises';
export const permittedCDN=raw=>{
 try{const u=new URL(raw);return u.protocol==='https:'&&!u.port&&!u.username&&!u.password&&['bilivideo.com','bilivideo.cn','bilivideo.net'].some(d=>u.hostname.endsWith('.'+d));}catch{return false;}
};
export async function downloadMedia({cookie,bvid,cid,output,audio=false,fetchImpl=globalThis.fetch}){
 if(!/^BV[A-Za-z0-9]{10}$/.test(bvid)||!/^\d{1,20}$/.test(String(cid)))return {ok:false,reason:'invalid_video'};
 const query=new URLSearchParams({bvid,cid:String(cid),qn:'64',fnval:'16',fourk:'0',platform:'pc',high_quality:'1'});
 const response=await fetchImpl('https://api.bilibili.com/x/player/playurl?'+query,{method:'GET',redirect:'error',signal:AbortSignal.timeout(20000),headers:{cookie,referer:'https://www.bilibili.com/','user-agent':'Mozilla/5.0'}});
 if(!response.ok)return {ok:false,reason:'media_unavailable'};
 const json=await response.json();if(json.code!==0)return {ok:false,reason:'media_unavailable'};
 const data=json.data||{};
 const streams=audio?[...(data.dash?.audio||[])].sort((a,b)=>a.bandwidth-b.bandwidth):[...(data.dash?.video||[])].sort((a,b)=>Math.abs((a.height||0)-720)-Math.abs((b.height||0)-720)||(a.bandwidth||0)-(b.bandwidth||0));
 const stream=streams[0];
 const candidates=[...new Set([stream?.baseUrl??stream?.base_url,...(stream?.backupUrl??stream?.backup_url??[]),...(!audio?(data.durl||[]).map(v=>v.url):[])])].filter(permittedCDN).slice(0,4);
 const cap=(audio?48:96)*1024*1024;
 for(const url of candidates){
  const temporary=output+'.part';let file;
  try{
   const r=await fetchImpl(url,{method:'GET',redirect:'error',signal:AbortSignal.timeout(50000),headers:{referer:'https://www.bilibili.com/video/'+bvid,'user-agent':'Mozilla/5.0',range:'bytes=0-'+(cap-1)}});
   const range=/^bytes 0-(\d+)\/(\d+)$/.exec(r.headers.get('content-range')||'');
   const length=Number(r.headers.get('content-length'))||0;
   if(!r.ok||!r.body||length>cap||(r.status===206&&(!range||Number(range[1])+1!==Number(range[2])||Number(range[2])>cap))){await r.body?.cancel();continue;}
   file=await open(temporary,'w',0o600);let bytes=0;
   for await(const chunk of r.body){bytes+=chunk.length;if(bytes>cap)throw Error('media_limit');await file.writeFile(chunk);}
   await file.close();file=null;
   const expected=range?Number(range[2]):length;if(!bytes||(expected&&bytes!==expected))throw Error('incomplete_media');
   await rename(temporary,output);
   return {ok:true,bytes,width:stream?.width||0,height:stream?.height||0,duration:Number(data.timelength||0)/1000,kind:audio?'audio':'video'};
  }catch{/* Only complete local files are accepted. */}finally{await file?.close().catch(()=>{});await rm(temporary,{force:true});}
 }
 return {ok:false,reason:'media_unavailable_or_too_large'};
}
