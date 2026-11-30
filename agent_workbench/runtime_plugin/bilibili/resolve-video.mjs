const hosts=new Set(['b23.tv','www.bilibili.com','bilibili.com','m.bilibili.com']);
function check(raw){
 const u=new URL(raw);
 if(u.protocol!=='https:'||u.username||u.password||u.port||!hosts.has(u.hostname))throw Error('unsupported_video_url');
 if(u.hostname==='b23.tv'&&!/^\/[A-Za-z0-9]{4,20}\/?$/.test(u.pathname))throw Error('unsupported_short_link');
 return u;
}
export async function resolveVideo(raw,{fetchImpl=globalThis.fetch}={}){
 try{
 let u=check(raw);
 for(let i=0;i<4;i++){
  const match=/^\/video\/(BV[A-Za-z0-9]{10})(?:\/|$)/.exec(u.pathname);
  if(u.hostname!=='b23.tv')return match?{ok:true,bvid:match[1],url:'https://www.bilibili.com/video/'+match[1]}:{ok:false,reason:'unsupported_video_url'};
  // Never carry account credentials on short-link requests or redirects.
  const r=await fetchImpl('https://b23.tv'+u.pathname,{method:'GET',redirect:'manual',signal:AbortSignal.timeout(12000),headers:{'user-agent':'Mozilla/5.0'}});
  await r.body?.cancel();
  if(![301,302,303,307,308].includes(r.status))return {ok:false,reason:'short_link_unresolved'};
  const location=r.headers.get('location');
  if(!location)return {ok:false,reason:'short_link_unresolved'};
  u=check(new URL(location,u).href);
 }
 return {ok:false,reason:'too_many_redirects'};
 }catch{return {ok:false,reason:'video_link_unavailable'};}
}
