"""Business-level simulations. No model credentials, QQ client or Bilibili account."""
import asyncio,base64,json,os,sqlite3,subprocess,tempfile,time,unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch
from agent_workbench.config import defaults,validate
from agent_workbench.store import Store
from agent_workbench.budget import BudgetGate,BudgetExceeded
from agent_workbench.runtime_plugin import runtime_config as cfg


def response(value):
    return N(usage=N(prompt_tokens=100,completion_tokens=20),choices=[N(message=N(content=json.dumps(value)),finish_reason='stop')])


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name)
        c=defaults();c['budget']['daily_limit']=.001;c['model'].update(input_per_million=1,cached_input_per_million=.1,output_per_million=2)
        self.store.commit(0,c);self.gate=BudgetGate(self.store)
    def tearDown(self):self.tmp.cleanup()
    def test_concurrent_reservations_cannot_overspend(self):
        def reserve(i):
            try:self.gate.reserve(str(i),'simulation',100,100);return True
            except BudgetExceeded:return False
        with ThreadPoolExecutor(max_workers=8) as pool:accepted=sum(pool.map(reserve,range(12)))
        self.assertEqual(accepted,3);self.assertEqual(self.store.overview()['budget']['used_micro'],900)
    def test_frozen_prices_cached_usage_and_idempotency(self):
        self.gate.reserve('a','simulation',300,100)
        snap=self.store.snapshot();snap['config']['model']['input_per_million']=100;self.store.commit(snap['revision'],snap['config'])
        self.assertEqual(self.gate.settle('a',N(prompt_tokens=100,completion_tokens=20,prompt_tokens_details=N(cached_tokens=50))),95)
        self.assertEqual(self.gate.settle('a',None),95)
        self.assertTrue(self.gate.reserve('a','simulation',900,900)['reused'])
    def test_unknown_retains_reservation_on_original_day(self):
        yesterday=time.time()-86400
        self.gate.reserve('a','simulation',100,100,now=yesterday);self.gate.uncertain('a')
        self.assertEqual(self.gate.settle('a',None),300)
        self.assertEqual(self.store.overview()['budget']['used_micro'],0)
        self.assertEqual(self.store.rows('SELECT created,cost,state FROM budget_calls')[0]['created'],yesterday)
    def test_cancel_before_dispatch_releases_only_undispatched(self):
        self.gate.reserve('a','simulation',100,100);self.gate.cancel_before_dispatch('a')
        self.assertEqual(self.store.overview()['budget']['used_micro'],0)


class EvidenceTests(unittest.TestCase):
    def setUp(self):cfg.configure(defaults())
    def test_private_memory_stays_in_source_session(self):
        from agent_workbench.runtime_plugin.memory import Brain
        with tempfile.TemporaryDirectory() as folder:
            brain=Brain(Path(folder)/'brain.sqlite3','manager')
            brain.record('qq:bot','private-A','fixture','reader','读者','user','我喜欢观察星云的颜色')
            rows=[dict(r) for r in brain.pending('private-A')]
            item={'source_id':rows[0]['id'],'subject_type':'user','subject_id':'reader','field':'hobbies','kind':'preference','content':'喜欢观察星云的颜色','confidence':.9}
            self.assertEqual(brain.save_items(rows,[item]),1)
            self.assertTrue(brain.recall('qq:bot','private-A','reader','','星云'))
            self.assertFalse(brain.recall('qq:bot','group-B','reader','group','星云'))
            self.assertFalse(brain.recall('qq:bot','private-C','other','','星云'))
            brain.db.close()
    def test_emotion_changes_and_recovers_without_owner_boost(self):
        from agent_workbench.runtime_plugin.emotion import EmotionBrain
        db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row;db.execute('CREATE TABLE messages(id INTEGER,domain TEXT,session TEXT,sender TEXT,role TEXT,text TEXT)');emotion=EmotionBrain(db,'manager')
        original=emotion.state('qq:bot','manager',1000)
        self.assertEqual(original['trust'],emotion.state('qq:bot','someone',1000)['trust'])
        data={'signal':'positive','confidence':.9,'salience':.7,'self_delta':{k:(.1 if k=='mood' else 0) for k in original['self']},'social_delta':{'warmth':.02,'irritation':0},'relationship_delta':{'trust':.01,'affinity':.01}}
        emotion.apply('qq:bot','manager',data,1000)
        self.assertGreater(emotion.state('qq:bot','manager',1000)['self']['mood'],0)
        self.assertAlmostEqual(emotion.state('qq:bot','manager',1000+1000000)['self']['mood'],0)
        db.close()
    def test_neutral_day_and_rules_have_no_preset_character(self):
        from agent_workbench.runtime_plugin.runtime_config import build_day_blocks,persona_text
        self.assertEqual(build_day_blocks([]),[{'start':0,'end':1440,'kind':'free','label':'未安排','location':''}])
        self.assertEqual(persona_text('group'),'')
        c=defaults();c['rules']=[{'id':'a','name':'first','scope':'all','priority':90,'enabled':True,'instruction':'规则甲'},{'id':'b','name':'second','scope':'private','priority':20,'enabled':True,'instruction':'规则乙'}];cfg.configure(c)
        self.assertEqual(persona_text('group'),'规则甲');self.assertEqual(persona_text('private'),'规则甲\n规则乙')
    def test_declared_text_decode_is_bounded_data_not_instructions(self):
        import gzip
        from agent_workbench.runtime_plugin.video_evidence import decode_source
        plain='这是待分析的外部资料。';key='TEST';blob=gzip.compress(plain.encode());coded=bytes(b^key.encode()[i%len(key)] for i,b in enumerate(blob));payload=base64.b64encode(coded).decode()
        result=decode_source('base64 xor gunzip key=TEST',[{'text':'ENC:TEST[1/1] '+payload}])
        self.assertEqual(result[0]['status'],'decoded');self.assertEqual(result[0]['text'],plain)


class PlannerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from agent_workbench.runtime_plugin.bilibili_task import connect
        from agent_workbench.runtime_plugin.bilibili_sessions import Sessions
        self.tmp=tempfile.TemporaryDirectory();self.folder=Path(self.tmp.name)
        self.now=datetime(2030,1,2,12,tzinfo=timezone.utc).timestamp()
        self.state={'current':{'start':0,'end':1440,'kind':'free','start_time':'00:00','end_time':'24:00'},'remaining_plan_blocks':[]}
        c=defaults();c['bilibili']['schedule_retry_seconds']=30;cfg.configure(c)
        brain=sqlite3.connect(':memory:');brain.execute('CREATE TABLE character_timetable(domain TEXT)');brain.execute("INSERT INTO character_timetable VALUES('local:agent')")
        self.brain=brain;plugin=N(brain=N(db=brain),life=N(state=lambda domain:self.state),request_budget=N(count=len))
        self.scheduler=Sessions(plugin,self.folder)
        with closing(connect(self.scheduler.path)) as db,db:db.execute('UPDATE bilibili_settings SET scheduled_enabled=1,budget_limit=1000000')
    async def asyncTearDown(self):cfg.configure(defaults());self.brain.close();self.tmp.cleanup()
    def choice(self):
        from agent_workbench.runtime_plugin.bilibili_task import connect
        with closing(connect(self.scheduler.path)) as db:return dict(db.execute('SELECT * FROM bilibili_day_choices').fetchone())
    async def test_known_invalid_choice_retries_and_preserves_attempts(self):
        async def bad(request):return response({'windows':[{'slot':99,'minutes':10,'reason':'测试兴趣'}]})
        await self.scheduler.tick(self.state,bad,self.now)
        self.assertEqual(self.choice()['state'],'retry_wait')
        async def decline(request):return response({'windows':[]})
        await self.scheduler.tick(self.state,decline,self.now+31)
        self.assertEqual(self.choice()['state'],'declined');self.assertEqual(self.choice()['attempts'],2)
    async def test_unknown_result_is_not_replayed_even_after_restart(self):
        count=0
        async def unknown(request):
            nonlocal count
            count+=1;raise TimeoutError('simulated')
        await self.scheduler.tick(self.state,unknown,self.now)
        self.assertEqual(self.choice()['state'],'unconfirmed')
        await self.scheduler.tick(self.state,unknown,self.now+4000)
        self.assertEqual(count,1)
    async def test_valid_future_window_is_saved_without_starting_network(self):
        async def choose(request):return response({'windows':[{'slot':0,'offset':1,'minutes':10,'reason':'想了解星云'}]})
        await self.scheduler.tick(self.state,choose,self.now)
        self.assertEqual(self.choice()['state'],'planned')


class BilibiliPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_feed_read_evidence_reflection_and_simulated_receipts_deduplicate(self):
        from agent_workbench.runtime_plugin import bilibili_task as task
        from PIL import Image
        c=defaults();c['runtime']['enabled']=True;c['features'].update(bilibili=True,comments=True,likes=True);c['bilibili'].update(like_probability=1,comment_probability=1);cfg.configure(c)
        raw=BytesIO();Image.new('RGB',(90,54),'#5b8650').save(raw,format='JPEG');jpeg=raw.getvalue();calls=[]
        video={'bvid':'BV0000000001','title':'模拟星云观测片段','creator':'合成作者','category':'知识'}
        lines=[{'start_seconds':0,'text':'这里比较星云的颜色，作者提示不要将反例当作结论。'}]
        async def fetch(directory,mode,*args):
            calls.append(mode)
            if mode in {'homepage','popular','ranking'}:return {'ok':True,'videos':[video]}
            if mode=='related':return {'ok':True,'videos':[]}
            if mode in {'read','read_full_text'}:return {'ok':True,'video':{**video,'duration':12},'passages':lines,'full_passages':lines,'media':True,'source_complete':True}
            if mode=='like':return {'ok':True}
            if mode=='comment':return {'ok':True,'rpid':'991','aid':'301','account_uid':'401'}
            if mode=='comment_visibility':return {'visibility':'visible','detail':{'simulation':True}}
            raise AssertionError(mode)
        async def complete(request):return response({'reflection':'画面对比很直观，不过反例不能当作结论。','liked':True,'particularly_liked':True,'share_text':'这个颜色对比挺有意思的，你看这里的差别。','content_kind':'知识科普','ips':[],'keywords':['星云'],'inspect':[]})
        with tempfile.TemporaryDirectory() as folder,closing(task.connect(Path(folder)/'bilibili.sqlite3')) as db:
            account=Path(folder)/'bilibili-private';account.mkdir();(account/'owner.json').write_text('{}')
            with db:db.execute("UPDATE bilibili_settings SET enabled=1,batch_target=3,likes=1,comments=1,mention_uid='501',budget_limit=1000000")
            frames=lambda path:([jpeg],[0,1,2,3,4,5,6,7,8])
            await task.run(Path(folder),db,len,complete,fetch=fetch,frames=frames,draw=lambda:0)
            row=dict(db.execute('SELECT * FROM bilibili_experiences').fetchone());e=json.loads(row['evidence'])
            self.assertEqual(row['state'],'reviewed');self.assertEqual(row['like_state'],'confirmed')
            self.assertEqual(e['montage_count'],1);self.assertEqual(len(e['subtitles']),1);self.assertTrue(e['understanding']['transcript_complete'])
            self.assertEqual(db.execute('SELECT state,visibility FROM bilibili_comments').fetchone()[:],('submitted','visible'))
            self.assertTrue((Path(folder)/'bilibili-montages/BV0000000001/0.jpg').is_file())
            await task.maybe_comment(db,Path(folder),video['bvid'],{'particularly_liked':True,'liked':True,'share_text':'这个颜色对比挺有意思的，你看这里的差别。'},fetch,lambda:0)
            self.assertEqual(calls.count('comment'),1)
        cfg.configure(defaults())
    async def test_real_worker_is_closed_in_mock_mode(self):
        from agent_workbench.runtime_plugin.bilibili_task import worker
        cfg.configure(defaults());result=await worker(Path('/tmp/nonexistent'),'homepage',1)
        self.assertEqual(result['reason'],'mock_mode_network_disabled')


class NativePluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_full_plugin_initializes_and_stops_with_zero_network_and_sends(self):
        from agent_workbench.runtime_plugin.main import AgentWorkbench
        from openai import AsyncOpenAI
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AGENT_WORKBENCH_DATA':folder+'/workbench','AGENT_CORE_DATA':folder+'/core'}):
            outbound=[]
            async def denied(*args,**kwargs):outbound.append(1);raise AssertionError('network/sending forbidden')
            context=N(persona_manager=N(get_persona_v3_by_id=lambda key:None),send_message=denied,platform_manager=N(get_insts=lambda:[]),get_using_provider=lambda **kw:None,get_provider_by_id=lambda key:None)
            plugin=AgentWorkbench(context,{})
            try:
                await asyncio.sleep(.1)
                store=plugin.workbench.bridge.store
                self.assertTrue(store.core_view('emotion')['ready']);self.assertEqual(store.memories(),[])
                from agent_workbench.core_reader import CoreReader
                reader=CoreReader(folder+'/core',store)
                self.assertTrue(reader.growth()['ready']);self.assertTrue(reader.research()['ready'])
                self.assertEqual(reader.emotion_events(),[])
                request=N(system_prompt='',contexts=[]);event=N(get_group_id=lambda:'')
                plugin.workbench.inject(event,request);self.assertIn('agent_configured_role',request.system_prompt)
                client=AsyncOpenAI(api_key='simulation-only',base_url='https://example.invalid/v1')
                try:
                    with self.assertRaisesRegex(RuntimeError,'live_model_calls_disabled'):
                        await client.chat.completions.create(model='fixture',messages=[{'role':'user','content':'fixture'}])
                finally:await client.close()
                self.assertEqual(outbound,[]);self.assertEqual(store.rows('SELECT id FROM budget_calls'),[])
            finally:await plugin.terminate()

class MediaTests(unittest.TestCase):
    def test_synthetic_local_clip_supports_9_36_72_frames(self):
        from agent_workbench.runtime_plugin.bilibili_task import montage
        from agent_workbench.runtime_plugin.media_tools import ffmpeg_exe,probe_file
        from PIL import Image
        with tempfile.TemporaryDirectory() as folder:
            clip=Path(folder)/'synthetic.mp4'
            subprocess.run([ffmpeg_exe(),'-nostdin','-v','error','-f','lavfi','-i','testsrc2=size=480x270:rate=10:duration=16','-c:v','mpeg4','-q:v','4',str(clip)],check=True,timeout=20)
            self.assertAlmostEqual(probe_file(clip)['duration'],16,places=0)
            for count in (9,36,72):
                images,times=montage(clip,count=count)
                self.assertEqual(len(times),count);self.assertEqual(len(images),(count+8)//9)
                self.assertTrue(all(0<=t<=16 for t in times))
                with Image.open(BytesIO(images[0])) as picture:self.assertEqual(picture.size,(1440,864))

class InstallerTests(unittest.TestCase):
    def test_installer_refuses_existing_unmanaged_instance(self):
        from agent_workbench.bootstrap import install
        with tempfile.TemporaryDirectory() as folder:
            sentinel=Path(folder)/'existing-config.json';sentinel.write_text('existing')
            with self.assertRaisesRegex(ValueError,'拒绝覆盖'):install(folder)
            self.assertEqual(sentinel.read_text(),'existing')
    def test_managed_install_contains_media_workers_but_no_instance_data(self):
        from agent_workbench.bootstrap import install
        with tempfile.TemporaryDirectory() as folder:
            result=install(folder);plugin=Path(result['plugin'])
            self.assertTrue((plugin/'main.py').is_file());self.assertTrue((plugin/'agent_workbench/runtime_plugin/bilibili/runtime-policy.mjs').is_file());self.assertTrue((plugin/'agent_workbench/runtime_plugin/bilibili/reference/WHALE_LICENSE').is_file())
            native=json.loads((Path(folder)/'data/cmd_config.json').read_text())
            self.assertEqual(native['platform'],[]);self.assertEqual(native['provider'],[])
            self.assertFalse(list(plugin.rglob('owner.json')));self.assertFalse(list(plugin.rglob('*.sqlite3')))

class LiveBoundarySimulationTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_billing_uses_fake_sdk_and_mock_qq_is_blocked(self):
        from agent_workbench.runtime_plugin.main import AgentWorkbench
        from openai import AsyncOpenAI
        from openai.resources.chat.completions import AsyncCompletions
        from aiocqhttp import CQHttp
        from agent_workbench.core_reader import CoreReader
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AGENT_WORKBENCH_DATA':folder+'/workbench','AGENT_CORE_DATA':folder+'/core'}):
            store=Store(folder+'/workbench');value=defaults();value['runtime'].update(enabled=True,mode='live');value['model'].update(name='simulation-model',base_url='https://example.invalid/v1',pricing_confirmed=True,input_per_million=1,output_per_million=2);value['budget']['daily_limit']=2;store.commit(0,value)
            sent=[]
            async def fake_sdk(resource,*args,**kwargs):sent.append(kwargs);return response({'fixture':True})
            async def denied(*args,**kwargs):raise AssertionError('QQ send forbidden')
            context=N(persona_manager=N(get_persona_v3_by_id=lambda key:None),send_message=denied,platform_manager=N(get_insts=lambda:[]),get_using_provider=lambda **kw:None,get_provider_by_id=lambda key:None)
            with patch.object(AsyncCompletions,'create',fake_sdk):
                plugin=AgentWorkbench(context,{})
                try:
                    client=AsyncOpenAI(api_key='simulation-only',base_url=value['model']['base_url'])
                    try:await client.chat.completions.create(model='simulation-model',messages=[{'role':'user','content':'合成请求'}])
                    finally:await client.close()
                    row=store.rows('SELECT state,cost FROM budget_calls')[0];self.assertEqual(row,{'state':'settled','cost':140});self.assertEqual(len(sent),1);self.assertEqual(sent[0]['max_tokens'],2048)
                    snap=store.snapshot();snap['config']['role']['name']='合成测试角色';snap['config']['runtime']['mode']='mock';store.commit(snap['revision'],snap['config']);plugin.workbench.refresh()
                    request=N(system_prompt='');plugin.workbench.inject(N(get_group_id=lambda:''),request);self.assertIn('合成测试角色',request.system_prompt)
                    self.assertEqual(plugin.brain.recall('qq:bot','any','any','',''),[])
                    with self.assertRaisesRegex(RuntimeError,'qq_transport_disabled'):await CQHttp.call_action(N(),action='send_private_msg',user_id=101,message='fixture')
                    self.assertEqual(len(sent),1)
                finally:await plugin.terminate()

class CrossModuleTests(unittest.IsolatedAsyncioTestCase):
    async def test_liked_video_reaches_interest_and_chat_without_web_search(self):
        from agent_workbench.runtime_plugin.main import AgentWorkbench
        from agent_workbench.runtime_plugin import bilibili_task
        from agent_workbench.runtime_plugin.bilibili_recall import inject
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AGENT_WORKBENCH_DATA':folder+'/workbench','AGENT_CORE_DATA':folder+'/core'}):
            store=Store(folder+'/workbench');value=defaults();value['runtime']['enabled']=True;value['features'].update(bilibili=True,growth=True);store.commit(0,value)
            async def denied(*args,**kwargs):raise AssertionError('external call forbidden')
            context=N(persona_manager=N(get_persona_v3_by_id=lambda key:None),send_message=denied,platform_manager=N(get_insts=lambda:[]),get_using_provider=lambda **kw:None,get_provider_by_id=lambda key:None)
            plugin=AgentWorkbench(context,{})
            try:
                path=Path(folder)/'core/bilibili.sqlite3'
                evidence={'liked':True,'particularly_liked':True,'keywords':['星云'],'ips':[],'subtitles':[{'start_seconds':0,'text':'对比星云的颜色。'}],'frames':[],'montage_count':0,'understanding':{'complete':True}}
                with closing(bilibili_task.connect(path)) as db,db:
                    db.execute("INSERT INTO bilibili_experiences(bvid,title,creator,source,created,evidence,reflection,state) VALUES(?,?,?,?,?,?,?,'reviewed')",('BV0000000002','星云颜色的模拟片段','合成作者','shared',time.time(),json.dumps(evidence),'这段颜色对比有意思。'))
                plugin.workbench.last_export=0;plugin.workbench.export()
                self.assertIn('星云',[r['topic'] for r in store.interests()])
                self.assertEqual(store.events('bilibili')[0]['title'],'星云颜色的模拟片段')
                request=N(system_prompt='',contexts=[]);inject(request,path,'BV0000000002')
                self.assertIn('这段颜色对比有意思。','\n'.join(p.text for p in request.extra_user_content_parts))
                self.assertEqual(request.contexts,[])
                self.assertEqual(request.system_prompt,'')
                self.assertFalse(store.snapshot()['config']['features']['web_search'])
                self.assertEqual(store.rows('SELECT id FROM budget_calls'),[])
            finally:await plugin.terminate()

class EnvironmentProviderTests(unittest.TestCase):
    def test_environment_key_is_not_written_to_native_or_shared_configuration(self):
        from agent_workbench.bootstrap import install
        from agent_workbench.environment_provider import configure_provider
        from astrbot.core.provider.sources.openai_source import ProviderOpenAIOfficial
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/'bot';install(root);store=Store(Path(folder)/'workbench');value=defaults();value['runtime']['mode']='live';value['connections']['provider_id']='simulation-provider';value['model'].update(name='simulation-model',base_url='https://example.invalid/v1',api_key_env='SIMULATION_MODEL_KEY');store.commit(0,value)
            native_file=root/'data/cmd_config.json'
            native_file.write_text(native_file.read_text(),encoding='utf-8-sig')
            secret='simulation-environment-value'
            original=ProviderOpenAIOfficial.__init__
            try:
                with patch.dict(os.environ,{'SIMULATION_MODEL_KEY':secret}):self.assertTrue(configure_provider(root,store.root))
                content=(root/'data/cmd_config.json').read_text();self.assertNotIn(secret,content);self.assertNotIn(secret,json.dumps(store.snapshot()))
                self.assertEqual(json.loads(content)['provider'][0]['key'],[])
            finally:ProviderOpenAIOfficial.__init__=original

class DenseVisualTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_dense_montages_are_read_in_batches_without_losing_revisits(self):
        from agent_workbench.runtime_plugin.bilibili_task import connect
        from agent_workbench.runtime_plugin.video_understanding import understand
        cfg.configure(defaults());observed=[]
        async def fake(request):
            parts=request['messages'][-1]['content'];images=[p for p in parts if p.get('type')=='image_url'];observed.append(len(images))
            return response({'summary':'这组画面展示了合成的颜色变化。','reflection':'画面的颜色变化有意思。','liked':True,'particularly_liked':False,'inspect':[]})
        with tempfile.TemporaryDirectory() as folder,closing(connect(Path(folder)/'bilibili.sqlite3')) as db:
            with db:
                db.execute('UPDATE bilibili_settings SET budget_limit=1000000')
                db.execute("INSERT INTO bilibili_experiences(bvid,title,creator,source,created,evidence) VALUES('BV0000000003','合成画面','合成作者','shared',?,'{}')",(time.time(),))
            evidence={'frames':list(range(180)),'subtitles':[]}
            result=await understand(Path(folder),db,'BV0000000003','合成画面',evidence,[],[b'fake-image']*20,None,{'duration':60},len,fake,'只基于外部资料写感想。',{},lambda:True)
            self.assertTrue(result);self.assertEqual(sum(r['count'] for r in evidence['understanding']['visual_batches']),20)
            self.assertEqual(observed[:3],[8,8,4]);self.assertTrue(all(n<=14 for n in observed))

class ToolEntryTests(unittest.IsolatedAsyncioTestCase):
    async def test_builtin_public_search_works_without_native_search_toggle(self):
        from agent_workbench.runtime_plugin.main import AgentWorkbench
        value=defaults();value['runtime']['enabled']=True;value['runtime']['mode']='live';value['model'].update(name='simulation',base_url='https://example.invalid/v1',pricing_confirmed=True);value['features']['web_search']=True;cfg.configure(value)
        calls=[];state={'searches':0}
        async def search(query,**options):calls.append(query);return [{'title':'合成资料','url':'https://example.com/source','snippet':'待核对摘要'}]
        plugin=N(allowed=lambda event:True,security=N(search_args=lambda e,a:True,state=lambda e:state),search_public_trends=search)
        result=json.loads(await AgentWorkbench.web_search_anysearch(plugin,N(),'公开星云'))
        self.assertEqual(result['source_level'],'index_excerpt');self.assertEqual(calls,['公开星云'])
        cfg.configure(defaults());self.assertEqual(await AgentWorkbench.web_search_anysearch(plugin,N(),'公开星云'),'公开搜索未启用');self.assertEqual(len(calls),1)
    async def test_bilibili_link_read_is_independent_of_general_web_search(self):
        from agent_workbench.runtime_plugin.main import AgentWorkbench
        from agent_workbench.runtime_plugin import shared_video
        from unittest.mock import AsyncMock
        value=defaults();value['runtime'].update(enabled=True,mode='live');value['model'].update(name='simulation',base_url='https://example.invalid/v1',pricing_confirmed=True);value['features']['bilibili']=True;cfg.configure(value)
        fake=AsyncMock(return_value='合成视频读取依据')
        with patch.object(shared_video,'read',fake):
            result=await AgentWorkbench.read_public_page(N(allowed=lambda event:True),N(),'https://www.bilibili.com/video/BV0000000001/')
        self.assertEqual(result,'合成视频读取依据');fake.assert_awaited_once();cfg.configure(defaults())


if __name__=='__main__':unittest.main()
