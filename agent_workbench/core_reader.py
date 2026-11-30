"""Owner-only read views of the new instance's databases and cached media."""
from contextlib import closing
import json,re,sqlite3
from pathlib import Path


class CoreReader:
    def __init__(self,directory,store):self.root=Path(directory).resolve() if directory else None;self.store=store

    def connect(self,name='brain.sqlite3'):
        if name not in {'brain.sqlite3','bilibili.sqlite3'} or self.root is None:raise FileNotFoundError('core_unavailable')
        path=self.root/name
        db=sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=3);db.row_factory=sqlite3.Row;db.execute('PRAGMA query_only=ON');return db

    def domain(self):
        ident=self.store.snapshot()['config']['connections']['bot_id']
        return 'qq:'+ident if ident else 'local:agent'

    def bind_config(self):
        from .runtime_plugin.runtime_config import configure
        configure(self.store.snapshot()['config'])

    def day(self,day):
        self.bind_config()
        from .runtime_plugin.agent_shared.diary import day_view
        try:
            with closing(self.connect()) as db:return {'ready':True,'data':day_view(db,self.domain(),day)}
        except (FileNotFoundError,sqlite3.OperationalError):return {'ready':False,'data':None}

    def growth(self):
        self.bind_config()
        from .runtime_plugin.agent_shared.development import read_development
        from .runtime_plugin.agent_shared.cognition import read_cognition
        from .runtime_plugin.agent_shared.milestones import read_milestones
        try:
            with closing(self.connect()) as db:return {'ready':True,'development':read_development(db,self.domain()),'cognition':read_cognition(db,domain=self.domain(),owner=True),'milestones':read_milestones(db,self.domain())}
        except (FileNotFoundError,sqlite3.OperationalError):return {'ready':False,'development':{},'cognition':{},'milestones':[]}

    def video(self,bvid):
        if not re.fullmatch(r'BV[A-Za-z0-9]{10}',bvid):raise ValueError('视频标识不正确')
        try:
            with closing(self.connect('bilibili.sqlite3')) as db:
                row=db.execute('SELECT * FROM bilibili_experiences WHERE bvid=?',(bvid,)).fetchone()
                if not row:return {'ready':False,'data':None}
                data=dict(row);data['evidence']=json.loads(data['evidence'])
                comments=[]
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='bilibili_comments'").fetchone():comments=[dict(r) for r in db.execute('SELECT bvid,text,state,rpid,created FROM bilibili_comments WHERE bvid=?',(bvid,))]
                data['comments']=comments;return {'ready':True,'data':data}
        except (FileNotFoundError,sqlite3.OperationalError):return {'ready':False,'data':None}

    def research(self):
        try:
            with closing(self.connect()) as db:
                rows=[dict(r) for r in db.execute("SELECT id,topic,state,query,reason,reflection,started,finished,error FROM exploration_runs WHERE topic<>'' ORDER BY started DESC LIMIT 100")]
                return {'ready':True,'items':rows}
        except (FileNotFoundError,sqlite3.OperationalError):return {'ready':False,'items':[]}

    def emotion_events(self):
        self.bind_config()
        from .runtime_plugin.agent_shared.affect_choices import read_choices
        try:
            with closing(self.connect()) as db:return [r for r in read_choices(db) if r.get('domain')==self.domain()]
        except (FileNotFoundError,sqlite3.OperationalError):return {}

    def emotion_transitions(self):
        try:
            with closing(self.connect()) as db:
                items=[]
                for r in db.execute('SELECT at,signal,before_json,after_json,origin FROM emotion_transitions WHERE domain=? ORDER BY at DESC LIMIT 100',(self.domain(),)):
                    items.append({'at':r['at'],'signal':r['signal'],'before':json.loads(r['before_json']),'after':json.loads(r['after_json']),'origin':r['origin']})
                return items
        except (FileNotFoundError,sqlite3.OperationalError):return []

    def montage(self,bvid,index):
        if self.root is None or not re.fullmatch(r'BV[A-Za-z0-9]{10}',bvid) or not re.fullmatch(r'\d{1,2}',index):raise ValueError('拼图参数不正确')
        path=(self.root/'bilibili-montages'/bvid/(str(int(index))+'.jpg')).resolve()
        if not path.is_relative_to(self.root/'bilibili-montages') or not path.is_file() or path.stat().st_size>3*1024*1024:raise FileNotFoundError('montage_not_cached')
        data=path.read_bytes()
        if not data.startswith(b'\xff\xd8'):raise ValueError('拼图格式不正确')
        return data
