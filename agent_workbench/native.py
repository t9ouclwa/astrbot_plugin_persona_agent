"""Install into the current AstrBot, with bidirectional native form/console sync."""
from copy import deepcopy
import asyncio,json,threading
from pathlib import Path
from .native_config import encode,decode
from .native_console import NativeConsole
from .store import Store,Conflict
from .config import defaults,upgrade
from .native_config import LEGACY_JSON_PATHS

PLUGIN='astrbot_plugin_persona_agent'

def merge_changed(before,after,current):
    if before==after:return deepcopy(current)
    if isinstance(before,dict) and isinstance(after,dict) and isinstance(current,dict):
        result=deepcopy(current)
        for key in set(before)|set(after):
            if key not in after:result.pop(key,None)
            elif key not in before:result[key]=deepcopy(after[key])
            else:result[key]=merge_changed(before[key],after[key],current.get(key))
        return result
    return deepcopy(after)


class NativeInstallation:
    def __init__(self,context,config,root=None):
        from astrbot.api.star import StarTools
        self.context=context;self.raw=config;self.lock=threading.RLock()
        self.root=Path(root) if root is not None else StarTools.get_data_dir(PLUGIN)
        self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.core=self.root/'core';self.workbench=self.root/'workbench'
        from .runtime_plugin.workbench import set_paths
        set_paths(self.core,self.workbench)
        self.store=Store(self.workbench);self.state=self.root/'native-form.json'
        previous=json.loads(self.state.read_text()) if self.state.is_file() else None
        self.migrating_form=bool(previous is not None and 'keywords' not in previous.get('role',{}))
        self.previous=upgrade(previous) if previous is not None else None
        self.sync();self.console=NativeConsole(self.store,self.core)
        self.plugin=None

    def sync(self):
        with self.lock:
            incoming=decode(self.raw,check=False)
            for attempt in range(3):
                snap=self.store.snapshot();candidate=deepcopy(snap['config'])
                if self.migrating_form:
                    def read(value,path):
                        for part in path.split('.'):value=value[part]
                        return value
                    def write(value,path,new):
                        parts=path.split('.')
                        for part in parts[:-1]:value=value[part]
                        value[parts[-1]]=deepcopy(new)
                    for path in LEGACY_JSON_PATHS:
                        if read(incoming,path)==read(defaults(),path):write(incoming,path,read(candidate,path))
                    incoming['role']['background_enabled']=candidate['role']['background_enabled']
                before=self.previous if self.previous is not None else snap['config']
                candidate=merge_changed(before,incoming,candidate)
                ident=candidate['connections']['provider_id']
                provider=self.context.get_provider_by_id(ident) if ident else None
                client=getattr(provider,'client',None)
                if provider and client and hasattr(client,'chat'):
                    candidate['model']['name']=provider.get_model()
                    candidate['model']['base_url']=str(client.base_url).rstrip('/')
                try:self.store.commit(snap['revision'],candidate);break
                except Conflict:
                    if attempt==2:raise
            encoded=encode(candidate)
            if dict(self.raw)!=encoded:
                self.raw.clear();self.raw.update(encoded)
                if hasattr(self.raw,'save_config'):self.raw.save_config()
            self.previous=candidate
            self.migrating_form=False
            payload=json.dumps(candidate,ensure_ascii=False,indent=2)+'\n'
            if not self.state.is_file() or self.state.read_text()!=payload:
                temp=self.state.with_suffix('.tmp');temp.write_text(payload);temp.chmod(0o600);temp.replace(self.state)

    def attach(self,plugin):
        self.plugin=plugin
        self.context.register_web_api('/'+PLUGIN+'/console',self.api,['GET','POST'],'Persona Agent 控制台')

    async def api(self):
        from astrbot.api.web import request,json_response,error_response
        if not request.username:return error_response('需要登录 AstrBot 管理面板',status_code=401)
        if request.method=='GET':path=request.query.get('path','');body=None
        else:
            if len(await request.body())>262144:return error_response('请求内容过大')
            data=await request.json(default={})
            if not isinstance(data,dict):return error_response('请求内容需要是对象')
            path=data.get('path','');body=data.get('body',{})
        if not isinstance(path,str):return error_response('接口路径不正确')
        if request.method=='GET' and path=='/api/providers':
            from .providers import provider_catalog
            return json_response(provider_catalog(self.context))
        status,value=await asyncio.to_thread(self.console.dispatch,request.username,request.method,path,body)
        if status>=400:return error_response(value.get('error','操作失败'),status_code=status)
        if request.method=='POST' and path=='/api/config/commit' and status==200:
            self.sync()
            if self.plugin:self.plugin.workbench.refresh()
        return json_response(value)

    def close(self):
        self.console.close()
        registered=getattr(self.context,'registered_web_apis',None)
        if isinstance(registered,list):registered[:]=[r for r in registered if r[1]!=self.api]
        from .runtime_plugin.workbench import set_paths
        set_paths(None,None)
