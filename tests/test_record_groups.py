"""Synthetic records only; never opens a running instance or external service."""
import base64,copy,hashlib,json,sqlite3,tempfile,unittest
from pathlib import Path
from agent_workbench.record_groups import TopicIndex,group_topics,growth_view,latest_interest,video_view
from agent_workbench.core_reader import CoreReader
from agent_workbench.store import Store
from agent_workbench.config import defaults
from agent_workbench.native_console import NativeConsole


class GroupingTests(unittest.TestCase):
    def test_generic_title_variants_merge_without_merging_sequels_or_subtopics(self):
        index=TopicIndex()
        self.assertEqual(index.key('合成音乐主题 - 维基百科，自由的百科全书'),index.key('合成音乐主题'))
        self.assertEqual(index.key('合成音乐主题 Steam官方故事简介（无关键剧透）'),index.key('合成音乐主题'))
        self.assertEqual(index.key('Ｓｙｎｔｈ (Test)'),index.key('synth(test)'))
        for a,b in [('合成游戏','合成游戏2'),('合成系列','合成系列的角色'),('合成作者','合成歌曲')]:self.assertNotEqual(index.key(a),index.key(b))

    def test_later_records_join_the_original_topic_in_time_order_without_mutation(self):
        rows=[dict(id=10,topic='合成音乐主题',updated=100,content='后续'),dict(id=2,topic='合成音乐主题 - 维基百科',updated=100,content='最初')]
        before=copy.deepcopy(rows);groups=group_topics(rows,TopicIndex(r['topic'] for r in rows))
        self.assertEqual(len(groups),1);self.assertEqual(groups[0]['first_record_id'],2)
        self.assertEqual([r['id'] for r in groups[0]['records']],[2,10]);self.assertEqual(rows,before)

    def test_latest_explicit_interest_wins_but_unknown_and_reviewed_records_are_kept(self):
        index=TopicIndex();obs=[dict(id=1,topic='合成主题',origin='bilibili',positive=1,at=1),dict(id=2,topic='合成主题 - 维基百科',origin='exploration',positive=0,at=2),dict(id=3,topic='合成主题',origin='chat',positive=1,at=3)]
        self.assertFalse(latest_interest(index,obs)[index.key('合成主题')])
        rows=[dict(id=1,topic='合成主题',kind='interest',active=1,reviewed=0,updated=1),dict(id=2,topic='合成主题',kind='view',active=1,reviewed=1,updated=2),dict(id=3,topic='未判断的主题',kind='interest',active=1,reviewed=0,updated=3)]
        view=growth_view(rows,{},[],index,obs)
        self.assertEqual(view['archived_count'],1);self.assertEqual(view['visible_records'],2)
        obs.append(dict(id=4,topic='合成主题',origin='bilibili',positive=1,at=4))
        self.assertEqual(growth_view(rows,{},[],index,obs)['archived_count'],0)

    def test_inactive_images_and_orphan_questions_do_not_create_active_interests(self):
        images=[dict(id=1,topic=None,active=1,status='saved',created=1),dict(id=2,topic='合成主题',active=0,status='saved',created=2)]
        view=growth_view([],{'interests':[dict(topic='旧主题',stage='paused')],'questions':[dict(topic='未确认问题',state='open')]},images,TopicIndex(),[])
        self.assertEqual(view['topics'],[]);self.assertEqual(view['saved_images'],1);self.assertEqual(view['hidden_images'],1)
        self.assertEqual(view['images'][0]['count'],1)

    def test_recorded_categories_classify_unrecognised_names(self):
        index=TopicIndex(['合成作品'],[dict(topic='合成作品',category='音乐')])
        self.assertEqual(group_topics([dict(id=1,topic='合成作品',updated=1)],index)[0]['category'],'音乐')

    def test_video_cleanup_keeps_unknown_judgments_receipts_and_costs(self):
        rows=[dict(bvid='a',title='合成反例',cost=20,evidence={'liked':False,'particularly_liked':True},comments=[{'rpid':'fixture'}]),dict(bvid='b',title='合成音乐',cost=30,evidence={'liked':True}),dict(bvid='c',title='未判断',cost=40,evidence={})]
        before=copy.deepcopy(rows);view=video_view(rows)
        self.assertEqual(view['archived_count'],1);self.assertEqual(view['interested_count'],1);self.assertEqual(view['other_bvids'],['c'])
        self.assertEqual(sum(r['cost'] for r in rows),90);self.assertEqual(rows,before)


class CoreRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.core=self.root/'core';self.core.mkdir();self.store=Store(self.root/'workbench')
        config=defaults();config['connections']['bot_id']='202';self.store.commit(0,config);self.reader=CoreReader(self.core,self.store)
        with sqlite3.connect(self.core/'brain.sqlite3') as db:
            db.executescript('''CREATE TABLE growth_items(id INTEGER PRIMARY KEY,domain TEXT,kind TEXT,topic TEXT,content TEXT,active INTEGER,reviewed INTEGER,updated REAL,created REAL,url TEXT);
CREATE TABLE exploration_runs(id INTEGER PRIMARY KEY,topic TEXT,state TEXT,query TEXT,reason TEXT,reflection TEXT,started REAL,finished REAL,error TEXT);
CREATE TABLE exploration_images(id INTEGER PRIMARY KEY,run_id INTEGER,file TEXT,page_url TEXT,image_url TEXT,caption TEXT,reason TEXT,status TEXT,active INTEGER,created REAL);
CREATE TABLE development_observations(id INTEGER PRIMARY KEY,domain TEXT,topic TEXT,origin TEXT,positive INTEGER,at REAL);
CREATE TABLE exploration_bilibili_sources(topic TEXT,bvid TEXT,active INTEGER,created REAL);''')
            for ident,title in [(1,'合成音乐主题 - 维基百科'),(2,'合成音乐主题')]:
                db.execute('INSERT INTO growth_items VALUES(?,?,?,?,?,?,?,?,?,?)',(ident,'qq:202','interest',title,'合成学习记录',1,0,ident*100,ident*100,''))
                db.execute('INSERT INTO exploration_runs VALUES(?,?,?,?,?,?,?,?,?)',(ident,title,'complete','合成查询','合成好奇','合成感想',ident*100,ident*100+1,''))
            db.execute("INSERT INTO growth_items VALUES(3,'qq:999','interest','另一个实例','不应显示',1,0,300,300,'')")
        with sqlite3.connect(self.core/'bilibili.sqlite3') as db:
            db.execute('CREATE TABLE bilibili_experiences(bvid TEXT,title TEXT,creator TEXT,source TEXT,created REAL,reflection TEXT,cost INTEGER,state TEXT,like_state TEXT,evidence TEXT)')
            for ident,evidence in [('BV0000000001',{'liked':False,'particularly_liked':True}),('BV0000000002',{'liked':True,'category':'音乐'}),('BV0000000003',{})]:
                db.execute('INSERT INTO bilibili_experiences VALUES(?,?,?,?,?,?,?,?,?,?)',(ident,'合成视频','合成作者','homepage',100,'合成感想',100,'reviewed','',json.dumps(evidence)))
        # One tiny synthetic PNG; never reads a user's image or account file.
        self.png=base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aX1cAAAAASUVORK5CYII=')
        cache=self.core/'discovery_images';cache.mkdir();self.filename=hashlib.sha256(self.png).hexdigest()+'.png';(cache/self.filename).write_bytes(self.png)
        with sqlite3.connect(self.core/'brain.sqlite3') as db:db.execute('INSERT INTO exploration_images VALUES(1,1,?,?,?,?,?,?,1,100)',(self.filename,'https://example.invalid/source','https://example.invalid/image','合成图片','合成收藏理由','saved'))

    def tearDown(self):
        from agent_workbench.runtime_plugin.runtime_config import configure
        configure(defaults());self.tmp.cleanup()

    def test_read_views_merge_topics_and_attach_history_without_writing_databases(self):
        before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.core.glob('*.sqlite3')}
        growth=self.reader.growth();research=self.reader.research();videos=self.reader.bilibili()['data']
        self.assertTrue(growth['ready']);self.assertEqual(len(growth['record_view']['topics']),1)
        self.assertEqual(growth['record_view']['topics'][0]['count'],2);self.assertEqual(growth['record_view']['saved_images'],1)
        self.assertEqual(research['topics'][0]['run_ids'],[1,2]);self.assertEqual(videos['record_view']['archived_count'],1)
        self.assertEqual(videos['record_view']['other_bvids'],['BV0000000003']);self.assertEqual(sum(r['cost'] for r in videos['items']),300)
        self.assertEqual(before,{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in self.core.glob('*.sqlite3')})
        self.assertNotIn('file',growth['record_view']['images'][0]['records'][0])

    def test_gallery_only_serves_active_cached_pngs_and_blocks_paths_symlinks_and_content(self):
        self.assertEqual(self.reader.gallery(1),self.png)
        for value in ('../1','0','1 OR 1=1','file:///etc/passwd'):
            with self.assertRaises(FileNotFoundError):self.reader.gallery(value)
        path=self.core/'discovery_images'/self.filename;path.unlink();outside=self.root/'outside.png';outside.write_bytes(self.png);path.symlink_to(outside)
        with self.assertRaises(FileNotFoundError):self.reader.gallery(1)
        path.unlink();path.write_bytes(b'<script>fixture</script>')
        with self.assertRaises(ValueError):self.reader.gallery(1)
        path.write_bytes(self.png)
        with sqlite3.connect(self.core/'brain.sqlite3') as db:db.execute('UPDATE exploration_images SET active=0')
        with self.assertRaises(FileNotFoundError):self.reader.gallery(1)

    def test_native_bridge_authentication_and_png_transport(self):
        bridge=NativeConsole(self.store,self.core)
        try:
            self.assertEqual(bridge.dispatch('','GET','/api/core/gallery?id=1')[0],401)
            code,data=bridge.dispatch('fixture-admin','GET','/api/core/gallery?id=1')
            self.assertEqual(code,200);self.assertEqual(base64.b64decode(data['image_data'].split(',')[1]),self.png)
            self.assertTrue(data['image_data'].startswith('data:image/png;base64,'))
            self.assertEqual(bridge.dispatch('fixture-admin','GET','/api/core/gallery?id=../1')[0],404)
        finally:bridge.close()

    def test_empty_installation_has_no_sample_role_interest_image_or_video(self):
        empty=CoreReader(None,Store(self.root/'empty'))
        self.assertEqual(empty.growth()['record_view']['topics'],[])
        self.assertEqual(empty.growth()['record_view']['images'],[])
        self.assertEqual(empty.bilibili()['data']['record_view']['total'],0)
        self.assertEqual(empty.interests()['topics'],[])
        self.assertEqual(empty.research()['topics'],[])
        self.assertFalse(any(empty.store.snapshot()['config']['role'].values()))
