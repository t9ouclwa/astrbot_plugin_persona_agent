"""Market install, native configuration and quota tests; no external endpoints."""
import ast,asyncio,importlib.util,json,os,sys,tempfile,types,unittest,zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch
from agent_workbench.config import defaults
from agent_workbench.native_config import encode,decode,schema
from agent_workbench.native import NativeInstallation
from agent_workbench.store import Store
from agent_workbench.budget import BudgetGate,BudgetExceeded
from scripts.package_plugin import package,generated


class NativeForm(dict):
    def save_config(self):self.saves=getattr(self,'saves',0)+1


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.store=Store(self.tmp.name);self.gate=BudgetGate(self.store)
    def tearDown(self):self.tmp.cleanup()
    def configure(self,**fields):
        snap=self.store.snapshot();snap['config']['budget'].update(fields);self.store.commit(snap['revision'],snap['config'])
    def test_token_only_limit_is_atomic_when_prices_are_zero(self):
        self.configure(cost_limit_enabled=False,token_limit_enabled=True,daily_token_limit=900)
        def attempt(i):
            try:self.gate.reserve(str(i),'fixture',100,200);return True
            except BudgetExceeded:return False
        with ThreadPoolExecutor(max_workers=8) as pool:self.assertEqual(sum(pool.map(attempt,range(10))),3)
        self.assertEqual(self.store.overview()['budget']['tokens']['used'],900)
    def test_switches_are_independent_and_disabling_does_not_erase_usage(self):
        self.configure(cost_limit_enabled=False,token_limit_enabled=False)
        self.gate.reserve('a','fixture',200,100)
        self.gate.settle('a',N(prompt_tokens=100,completion_tokens=20,prompt_tokens_details=N(cached_tokens=50)))
        self.configure(cost_limit_enabled=True,token_limit_enabled=False,daily_limit=0)
        # Zero rates do not charge currency, but token accounting is retained.
        self.gate.reserve('b','fixture',500,100)
        self.configure(cost_limit_enabled=False,token_limit_enabled=True,daily_token_limit=700)
        with self.assertRaisesRegex(BudgetExceeded,'token_limit'):self.gate.reserve('c','fixture',1,1)
        self.assertEqual(self.store.overview()['budget']['tokens'],{'used':720,'input':100,'output':20,'cached':50})
        self.configure(cost_limit_enabled=False,token_limit_enabled=False)
        self.gate.reserve('d','fixture',10000,100)
        self.assertEqual(self.store.overview()['budget']['tokens']['used'],10820)
    def test_unknown_and_cancelled_calls_keep_or_release_tokens(self):
        self.configure(cost_limit_enabled=False,token_limit_enabled=True,daily_token_limit=500)
        self.gate.reserve('a','fixture',200,100);self.gate.uncertain('a');self.gate.settle('a',None)
        self.gate.reserve('b','fixture',100,100);self.gate.cancel_before_dispatch('b')
        self.assertEqual(self.store.overview()['budget']['tokens']['used'],300)
        self.gate.reserve('c','fixture',100,100)
        with self.assertRaises(BudgetExceeded):self.gate.reserve('d','fixture',1,1)
    def test_cost_limit_still_blocks_when_token_limit_is_disabled(self):
        snap=self.store.snapshot();snap['config']['model']['input_per_million']=1;self.store.commit(snap['revision'],snap['config'])
        self.configure(cost_limit_enabled=True,token_limit_enabled=False,daily_limit=0)
        with self.assertRaisesRegex(BudgetExceeded,'daily_budget'):self.gate.reserve('a','fixture',1,1)


class NativeConfigTests(unittest.TestCase):
    def test_native_form_round_trip_and_empty_persona(self):
        value=defaults();self.assertEqual(decode(encode(value)),value)
        form=schema();self.assertEqual(form['role']['items']['personality']['default'],'')
        self.assertEqual(form['features']['items']['bilibili']['type'],'bool')
        self.assertEqual(form['budget']['items']['daily_limit']['type'],'float')
        self.assertFalse(form['budget']['items']['token_limit_enabled']['default'])
    def test_console_and_native_form_sync_without_reverting_or_erasing_history(self):
        with tempfile.TemporaryDirectory() as folder:
            form=NativeForm(encode(defaults()));form['role']['name']='合成角色'
            native=NativeInstallation(N(get_provider_by_id=lambda key:None),form,folder)
            try:
                self.assertEqual(native.store.snapshot()['config']['role']['name'],'合成角色')
                snap=native.store.snapshot();snap['config']['role']['speaking_style']='合成表达习惯';native.store.commit(snap['revision'],snap['config'])
                native.sync();self.assertEqual(form['role']['speaking_style'],'合成表达习惯')
                form['features']['bilibili']=True;native.sync()
                config=native.store.snapshot()['config'];self.assertTrue(config['features']['bilibili']);self.assertEqual(config['role']['speaking_style'],'合成表达习惯')
                native.sync();revision=native.store.snapshot()['revision'];native.sync();self.assertEqual(native.store.snapshot()['revision'],revision)
                form['role']['attributes']='{"自定义.字段":"合成资料"}';native.sync()
                form['role']['attributes']='{}';native.sync()
                self.assertEqual(native.store.snapshot()['config']['role']['attributes'],{})
            finally:native.close()
            reopened=NativeInstallation(N(get_provider_by_id=lambda key:None),form,folder)
            try:self.assertEqual(reopened.store.snapshot()['config']['role']['speaking_style'],'合成表达习惯')
            finally:reopened.close()
    def test_bridge_auth_user_draft_isolation_and_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            native=NativeInstallation(N(get_provider_by_id=lambda key:None),NativeForm(encode(defaults())),folder)
            try:
                call=native.console.dispatch
                self.assertEqual(call('', 'GET','/api/config')[0],401)
                self.assertEqual(call('admin','GET','/access-key.txt')[0],404)
                snap=native.store.snapshot();candidate=snap['config'];candidate['role']['name']='合成设定'
                status,draft=call('admin','POST','/api/config/preview',{'revision':snap['revision'],'config':candidate});self.assertEqual(status,200)
                payload={'token':draft['token'],'confirm':True}
                self.assertEqual(call('another-admin','POST','/api/config/commit',payload)[0],400)
                self.assertEqual(call('admin','POST','/api/config/commit',{'token':draft['token'],'confirm':False})[0],403)
                self.assertEqual(call('admin','POST','/api/config/commit',payload)[0],200)
                self.assertEqual(native.store.snapshot()['config']['role']['name'],'合成设定')
            finally:native.close()


class MarketPackageTests(unittest.TestCase):
    def test_archive_has_native_entry_resources_and_no_runtime(self):
        root=Path(__file__).resolve().parents[1]
        for name,content in generated().items():self.assertEqual((root/name).read_bytes(),content,name)
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/'plugin.zip';result=package(output);self.assertLess(result['zip_bytes'],16*1024*1024)
            with zipfile.ZipFile(output) as archive:
                names=archive.namelist();prefix='astrbot_plugin_persona_agent/'
                for n in ['main.py','metadata.yaml','_conf_schema.json','requirements.txt','views/console/index.html','agent_workbench/runtime_plugin/bilibili/worker.mjs']:
                    self.assertIn(prefix+n,names)
                self.assertFalse(any(any(p in name for p in ['/data/','/runtime/','__pycache__','owner.json','access-key.txt']) for name in names))


class MarketLoggingTests(unittest.TestCase):
    def test_installable_archive_uses_only_astrbot_logging_interface(self):
        forbidden = {'logging', 'loguru'}
        violations = []
        logger_imports = 0
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / 'plugin.zip'
            package(output)
            with zipfile.ZipFile(output) as archive:
                for name in archive.namelist():
                    if not name.endswith('.py'):
                        continue
                    for node in ast.walk(ast.parse(archive.read(name), filename=name)):
                        if isinstance(node, ast.Import):
                            if any(alias.name.split('.')[0] in forbidden for alias in node.names):
                                violations.append((name, node.lineno, 'logger import'))
                        elif isinstance(node, ast.ImportFrom):
                            if (node.module or '').split('.')[0] in forbidden:
                                violations.append((name, node.lineno, 'logger import'))
                            if node.module == 'astrbot.api':
                                logger_imports += sum(alias.name == 'logger' for alias in node.names)
                        elif isinstance(node, ast.Call):
                            func = node.func
                            called = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ''
                            if called == 'getLogger':
                                violations.append((name, node.lineno, 'logger factory'))
                            if called in {'__import__', 'import_module'} and node.args:
                                arg = node.args[0]
                                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value.split('.')[0] in forbidden:
                                    violations.append((name, node.lineno, 'dynamic logger import'))
        self.assertGreater(logger_imports, 0)
        self.assertEqual(violations, [], violations)

    def test_usage_persistence_failure_is_reported_through_framework_logger(self):
        from agent_workbench.runtime_plugin import usage_meter
        with tempfile.TemporaryDirectory() as folder:
            ledger = usage_meter.UsageLedger(Path(folder) / 'usage.sqlite3')
            with patch.object(usage_meter, 'logger') as output, patch.object(
                usage_meter.sqlite3, 'connect', side_effect=usage_meter.sqlite3.OperationalError('synthetic write failure')
            ):
                ledger.record('fixture', 'fixture-model', N(usage=None))
            output.warning.assert_called_once_with('Model usage could not be saved')

    def test_context_overflow_preserves_framework_info_and_warning_levels(self):
        from agent_workbench.runtime_plugin import request_budget
        with tempfile.TemporaryDirectory() as folder:
            guard = request_budget.RequestBudget(lambda event: False, Path(folder) / 'absent-tokenizer.json')
            for limit, level in [(100, 'info'), (request_budget.INPUT_LIMIT, 'warning')]:
                with self.subTest(level=level), patch.object(request_budget, 'logger') as output:
                    current = 'x' * (limit + 1000)
                    messages = [{'role': 'user', 'content': 'earlier'},
                                {'role': 'assistant', 'content': 'acknowledged'},
                                {'role': 'user', 'content': current}]
                    packed = guard.bound(messages, None, 'private', limit=limit, query=current)
                    self.assertEqual(packed[-1]['content'], current)
                    calls = [call for call in getattr(output, level).call_args_list
                             if call.args and str(call.args[0]).startswith('Agent context exceeds packing target:')]
                    self.assertEqual(len(calls), 1)


class NativeRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_entry_scopes_fake_model_and_qq_and_applies_persona(self):
        from openai import AsyncOpenAI
        from openai.resources.chat.completions import AsyncCompletions
        from aiocqhttp import CQHttp
        from astrbot.api.star import StarTools
        from astrbot.core.star.star import star_map
        root=Path(__file__).resolve().parents[1];name='native_market_fixture'
        module=types.ModuleType(name);module.__path__=[str(root)];sys.modules[name]=module
        spec=importlib.util.spec_from_file_location(name+'.main',root/'main.py');entry=importlib.util.module_from_spec(spec);sys.modules[spec.name]=entry;spec.loader.exec_module(entry)
        self.assertIs(star_map[spec.name].star_cls_type,entry.AgentWorkbench)
        calls=[];sends=[]
        async def fake_sdk(resource,*args,**kwargs):
            calls.append(kwargs);return N(usage=N(prompt_tokens=100,completion_tokens=20),choices=[])
        async def fake_qq(client,action,**params):sends.append((action,params));return {'fixture':True}
        client=AsyncOpenAI(api_key='simulation-only',base_url='https://example.invalid/v1')
        provider=N(client=client,get_model=lambda:'fixture-model')
        apis=[]
        context=N(persona_manager=N(get_persona_v3_by_id=lambda key:None),send_message=fake_qq,
            platform_manager=N(get_insts=lambda:[]),get_provider_by_id=lambda key:provider if key=='fixture' else None,
            get_using_provider=lambda **kw:provider,register_web_api=lambda *args:apis.append(args),registered_web_apis=apis)
        value=defaults();value['runtime'].update(enabled=True,mode='live');value['features']['qq']=True
        value['role']['name']='合成角色';value['connections'].update(provider_id='fixture',owner_id='101',bot_id='202')
        value['budget'].update(cost_limit_enabled=False,token_limit_enabled=True,daily_token_limit=100000)
        with tempfile.TemporaryDirectory() as folder,patch.object(StarTools,'get_data_dir',return_value=Path(folder)),patch.object(AsyncCompletions,'create',fake_sdk),patch.object(CQHttp,'call_action',fake_qq):
            plugin=entry.AgentWorkbench(context,NativeForm(encode(value)))
            try:
                self.assertTrue(apis)
                login=importlib.import_module(name+'.agent_workbench.bilibili_login')
                with patch.dict(sys.modules,{'agent_workbench':None}):
                    local_login=login.BilibiliLogin(plugin.native.core,plugin.native.store)
                    self.assertTrue(local_login.worker.is_file())
                    self.assertIn('runtime_plugin',str(local_login.worker))
                await client.chat.completions.create(model='unrelated-model',messages=[])
                self.assertEqual(plugin.native.store.rows('SELECT id FROM budget_calls'),[])
                meter=sys.modules[name+'.agent_workbench.runtime_plugin.usage_meter']
                await meter.tagged('chat',client.with_options(timeout=1).chat.completions.create,model='fixture-model',messages=[{'role':'user','content':'合成输入'}])
                self.assertEqual(plugin.native.store.overview()['budget']['tokens']['used'],120)
                self.assertEqual(len(calls),2)
                request_budget=sys.modules[name+'.agent_workbench.runtime_plugin.request_budget']
                turn=request_budget.CURRENT_SCOPE.set(request_budget.TurnBudget('private','chat'))
                try:await client.chat.completions.create(model='fixture-model',messages=[{'role':'user','content':'合成对话'}])
                finally:request_budget.CURRENT_SCOPE.reset(turn)
                self.assertEqual(plugin.native.store.overview()['budget']['tokens']['used'],240)
                event=N(get_self_id=lambda:'202',get_sender_id=lambda:'101',get_group_id=lambda:'',get_extra=lambda key:None,is_private_chat=lambda:True,unified_msg_origin='fixture:FriendMessage:101')
                req=N(system_prompt='');await plugin.compose_scene_persona(event,req);await plugin.compose_scene_persona(event,req)
                self.assertEqual(req.system_prompt.count('名称：合成角色'),1)
                foreign=N(get_self_id=lambda:'202',get_sender_id=lambda:'999',get_group_id=lambda:'',unified_msg_origin='fixture:FriendMessage:999')
                await plugin.finalize_reply(foreign)  # No result accessor: a foreign event must be untouched.
                await CQHttp.call_action(N(),action='send_private_msg',user_id=999,message='mock-only')
                self.assertEqual(len(sends),1)
                installed=AsyncCompletions.create
                async def later_hook(resource,*args,**kwargs):return await installed(resource,*args,**kwargs)
                AsyncCompletions.create=later_hook
            finally:await plugin.terminate()
            self.assertIs(AsyncCompletions.create,later_hook);self.assertIs(CQHttp.call_action,fake_qq)
            await meter.tagged('chat',client.chat.completions.create,model='fixture-model',messages=[])
            self.assertEqual(plugin.native.store.overview()['budget']['tokens']['used'],240)
            AsyncCompletions.create=fake_sdk
        await client.close()
