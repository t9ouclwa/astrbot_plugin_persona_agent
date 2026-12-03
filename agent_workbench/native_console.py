"""Authenticated AstrBot bridge adapter; reuse console handlers without a socket."""
import base64
from email.message import Message
from io import BytesIO
import json,secrets,threading,time
from types import SimpleNamespace
from urllib.parse import urlsplit
from .server import Auth, Handler


class NativeConsole:
    def __init__(self,store,core):
        self.key=secrets.token_urlsafe(48)
        self.server=SimpleNamespace(store=store,core_data=core,auth=Auth(self.key),public_origin='',
            hosts={'plugin.internal'},origins=set(),drafts={},draft_lock=threading.RLock(),login_service=None)
        self.users={};self.lock=threading.RLock()

    def dispatch(self,username,method,path,body=None):
        if not username:return 401,{'error':'需要登录 AstrBot 管理面板'}
        parsed=urlsplit(path)
        if parsed.scheme or parsed.netloc or not parsed.path.startswith('/api/') or parsed.path in {'/api/login','/api/logout'}:
            return 404,{'error':'接口不存在'}
        if method not in {'GET','POST'}:return 405,{'error':'请求方式不支持'}
        with self.lock:
            token=self.users.get(username)
            session=self.server.auth.sessions.get(token)
            if not session or session['expires']<=time.time():
                token,session=self.server.auth.login(self.key);self.users[username]=token
            handler=Handler.__new__(Handler);handler.server=self.server;handler.path=path
            headers=Message();headers['Host']='plugin.internal';headers['Cookie']='agent_session='+token
            headers['X-CSRF-Token']=session['csrf'];handler.headers=headers
            result=[]
            def send(status,data,content_type='application/json; charset=utf-8',cookie=None):
                if isinstance(data,bytes):
                    if content_type not in {'image/jpeg','image/png'}:raise ValueError('仅允许读取本机缓存图片')
                    data={'image_data':'data:'+content_type+';base64,'+base64.b64encode(data).decode()}
                result.append((status,data))
            handler.send=send
            if method=='GET':handler.do_GET()
            else:
                if not isinstance(body,dict):return 400,{'error':'请求内容需要是对象'}
                payload=dict(body)
                if path in {'/api/config/commit','/api/bilibili/login'} and payload.get('confirm') is True:payload['key']=self.key
                raw=json.dumps(payload,ensure_ascii=False,allow_nan=False).encode()
                headers['Content-Type']='application/json';headers['Content-Length']=str(len(raw));handler.rfile=BytesIO(raw)
                handler.do_POST()
            return result[0]

    def close(self):
        if self.server.login_service:self.server.login_service.close()
        self.server.auth.sessions.clear();self.users.clear()
