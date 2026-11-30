"""Local QR flow, session-bound and explicitly confirmed before credential save."""
from importlib import resources
import json,os,queue,subprocess,threading,time
from pathlib import Path


class BilibiliLogin:
    def __init__(self,core_data,store):
        self.core=Path(core_data) if core_data else None;self.store=store
        self.worker=resources.files(__package__+'.runtime_plugin')/'bilibili/worker.mjs'
        self.lock=threading.RLock();self.process=None;self.session=None;self.started=0;self.lines=None

    def close(self):
        with self.lock:
            if self.process and self.process.poll() is None:
                self.process.kill()
                try:self.process.communicate(timeout=3)
                except subprocess.TimeoutExpired:pass
            self.process=None;self.session=None

    def request(self,session,action,key=''):
        if action=='cancel':
            if self.session==session:self.close()
            return {'ok':True}
        config=self.store.snapshot()['config']
        if config['runtime']['mode']!='live':return {'ok':False,'reason':'mock_mode_login_disabled'}
        if not config['features']['bilibili'] or self.core is None:return {'ok':False,'reason':'bilibili_not_configured'}
        if action not in {'start','poll','confirm'}:raise ValueError('登录操作不支持')
        with self.lock:
            if action=='start':
                self.close();self.session=session;self.started=time.time();self.lines=queue.Queue()
                directory=self.core/'bilibili-private';directory.mkdir(parents=True,exist_ok=True,mode=0o700)
                worker=self.worker
                self.process=subprocess.Popen(['node',str(worker),'qr',str(directory)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,
                    env={**os.environ,'AGENT_WORKBENCH_DATA':str(self.store.root)})
                def read_lines(process,lines):
                    try:
                        for line in process.stdout:
                            if len(line)>200000:break
                            lines.put(line)
                    finally:lines.put(None)
                threading.Thread(target=read_lines,args=(self.process,self.lines),daemon=True).start()
            if self.session!=session or time.time()-self.started>300 or not self.process:raise ValueError('登录会话已失效，请重新获取二维码')
            try:
                self.process.stdin.write(json.dumps({'action':action,'key':key})+'\n');self.process.stdin.flush()
                raw=self.lines.get(timeout=20)
                if raw is None:raise ValueError('登录程序已退出')
                reply=json.loads(raw)
                if action=='confirm' and reply.get('ok'):self.close()
                return reply
            except (OSError,ValueError,queue.Empty):
                self.close();return {'ok':False,'reason':'login_unavailable'}
