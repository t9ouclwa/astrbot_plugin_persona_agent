"""Owner-only read views of the new instance's databases and cached media."""
from contextlib import closing
import json,re,sqlite3
from pathlib import Path
from .record_groups import TopicIndex, group_topics, growth_view, latest_interest, video_view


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

    @staticmethod
    def tables(db):return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def record_index(self,db=None):
        topics=[];metadata=[]
        if db is not None:
            known=self.tables(db)
            for table in ('growth_items','development_observations'):
                if table in known:topics.extend(r[0] for r in db.execute('SELECT DISTINCT topic FROM '+table+' WHERE domain=?',(self.domain(),)))
            if 'exploration_runs' in known:topics.extend(r[0] for r in db.execute("SELECT DISTINCT topic FROM exploration_runs WHERE topic<>''"))
            if 'exploration_bilibili_sources' in known:
                videos={r['bvid']:r['evidence'] for r in self.video_items()}
                for row in db.execute('SELECT topic,bvid FROM exploration_bilibili_sources WHERE active=1 ORDER BY created'):
                    if row['bvid'] in videos:metadata.append({**videos[row['bvid']],'topic':row['topic']})
        return TopicIndex(topics,metadata)

    def interests(self):
        items=self.store.interests()
        return {'items':items,'topics':group_topics(items,TopicIndex(r['topic'] for r in items))}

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
            with closing(self.connect()) as db:
                known=self.tables(db);development=read_development(db,self.domain())
                items=[dict(r) for r in db.execute('SELECT * FROM growth_items WHERE domain=? ORDER BY updated DESC',(self.domain(),))] if 'growth_items' in known else []
                observations=[dict(r) for r in db.execute('SELECT id,topic,origin,positive,at FROM development_observations WHERE domain=?',(self.domain(),))] if 'development_observations' in known else []
                images=[]
                if 'exploration_images' in known:
                    topic='r.topic' if 'exploration_runs' in known else "''"
                    join=' LEFT JOIN exploration_runs r ON r.id=i.run_id' if 'exploration_runs' in known else ''
                    images=[dict(r) for r in db.execute('SELECT i.id,i.run_id,i.page_url,i.image_url,i.caption,i.reason,i.status,i.active,i.created,'+topic+' topic FROM exploration_images i'+join+' ORDER BY i.created DESC')]
                return {'ready':True,'development':development,'cognition':read_cognition(db,domain=self.domain(),owner=True),'milestones':read_milestones(db,self.domain()),
                        'record_view':growth_view(items,development,images,self.record_index(db),observations)}
        except (FileNotFoundError,sqlite3.OperationalError):return {'ready':False,'development':{},'cognition':{},'milestones':{},'record_view':growth_view([],{},[],TopicIndex(),[])}

    def video_items(self):
        try:
            with closing(self.connect('bilibili.sqlite3')) as db:
                evidence="CASE WHEN json_valid(evidence) THEN evidence ELSE '{}' END"
                columns=','.join("json_extract("+evidence+",'$."+key+"') "+key for key in ('liked','particularly_liked','category','content_kind','montage_count'))
                rows=[dict(r) for r in db.execute('SELECT bvid,title,creator,source,created,reflection,cost,state,like_state,'+columns+",coalesce(json_array_length(json_extract("+evidence+",'$.subtitles')),0) subtitle_count FROM bilibili_experiences ORDER BY created DESC")]
                for row in rows:
                    for key in ('liked','particularly_liked'):row[key]=bool(row[key]) if row[key] in (0,1) else None
                    row['evidence']={key:row[key] for key in ('liked','particularly_liked','category','content_kind')}
                return rows
        except (FileNotFoundError,sqlite3.OperationalError):return []

    def bilibili(self):
        view=self.store.core_view('bilibili');data=dict(view.get('data') or {})
        items=self.video_items()
        if not items:
            items=[{**row,'evidence':{key:row.get(key) if row.get(key+'_observed') else None for key in ('liked','particularly_liked')}} for row in data.get('items',[])]
        data.update(items=items,record_view=video_view(items))
        return {**view,'data':data}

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
                rows=[dict(r) for r in db.execute("SELECT id,topic,state,query,reason,reflection,started,finished,error FROM exploration_runs WHERE topic<>'' ORDER BY started DESC")]
                index=self.record_index(db)
                observations=[dict(r) for r in db.execute('SELECT id,topic,origin,positive,at FROM development_observations WHERE domain=?',(self.domain(),))] if 'development_observations' in self.tables(db) else []
                interest=latest_interest(index,observations)
                visible=[row for row in rows if interest.get(index.key(row['topic'])) is not False]
                groups=group_topics(visible,index,stamp='started')
                for group in groups:group['run_ids']=[row['id'] for row in group.pop('records')]
                return {'ready':True,'items':visible,'topics':groups,'archived_count':len(rows)-len(visible)}
        except (FileNotFoundError,sqlite3.OperationalError):return {'ready':False,'items':[],'topics':[],'archived_count':0}

    def gallery(self,ident):
        if self.root is None or not re.fullmatch(r'[1-9]\d{0,12}',str(ident)):raise FileNotFoundError('image_unavailable')
        with closing(self.connect()) as db:row=db.execute("SELECT file FROM exploration_images WHERE id=? AND active=1 AND status='saved'",(str(ident),)).fetchone()
        if not row or not re.fullmatch(r'[a-f0-9]{64}\.png',str(row['file'])):raise FileNotFoundError('image_unavailable')
        cache=(self.root/'discovery_images').resolve();path=(cache/row['file']).resolve()
        if not cache.is_relative_to(self.root) or not path.is_relative_to(cache) or not path.is_file() or path.stat().st_size>3*1024*1024:raise FileNotFoundError('image_unavailable')
        data=path.read_bytes()
        if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('图片格式不正确')
        return data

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
