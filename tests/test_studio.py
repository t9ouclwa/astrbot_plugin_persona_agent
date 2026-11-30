"""Companion configuration and real runtime gates, using synthetic data only."""
import json,os,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace as N
from unittest.mock import patch
from agent_workbench.config import defaults,upgrade,validate
from agent_workbench.native_config import encode,decode,schema
from agent_workbench.native import NativeInstallation
from agent_workbench.store import Store
from agent_workbench.providers import provider_catalog
from agent_workbench.runtime_plugin import runtime_config as cfg


class CompanionConfigurationTests(unittest.TestCase):
    def tearDown(self):cfg.configure(defaults())
    def test_keywords_and_emotional_catchphrases_reach_role_without_background(self):
        c=defaults();c['role'].update(keywords=['温柔','好奇'],catchphrases=[{'text':'合成口癖','emotion':'亲近','context':'合成场景'}],background='不应使用的合成背景')
        cfg.configure(c);prompt=cfg.persona_text('private')
        self.assertIn('性格关键词：温柔、好奇',prompt);self.assertIn('表达的感情：亲近',prompt);self.assertIn('不每句重复',prompt);self.assertNotIn('不应使用',prompt)
        c['role']['background_enabled']=True;cfg.configure(c);self.assertIn('不应使用的合成背景',cfg.persona_text())
    def test_old_config_preserves_persona_and_memory_without_enabling_new_learning(self):
        old=defaults();old['role']['background']='旧版合成背景';old['memory']['max_inject']=3
        for key in ('background_enabled','keywords','catchphrases'):old['role'].pop(key)
        c=upgrade(old);self.assertTrue(c['role']['background_enabled']);self.assertEqual(c['memory']['max_inject'],3);self.assertFalse(c['features']['growth']);self.assertFalse(c['features']['emotion'])
    def test_native_form_is_structured_and_accepts_legacy_json(self):
        c=defaults();c['role']['catchphrases']=[{'text':'合成语句','emotion':'平静','context':''}]
        c['rules']=[{'id':'keep','name':'合成约定','scope':'private','priority':70,'instruction':'合成内容','enabled':True}]
        c['role']['attributes']={'schema_version':'普通属性'}
        self.assertEqual(decode(encode(c)),c)
        form=schema();self.assertEqual(form['role']['items']['catchphrases']['type'],'template_list');self.assertEqual(form['rules']['type'],'template_list');self.assertEqual(form['memory']['type'],'object');self.assertEqual(form['emotion']['type'],'object')
        raw=encode(c);raw['memory']=json.dumps(c['memory']);self.assertEqual(decode(raw)['memory'],c['memory'])
        raw['rules']=[{'__template_key':'rule','name':'','instruction':'普通表单规则','scope':'all','priority':50,'enabled':True}]
        self.assertEqual(decode(raw)['rules'][0]['name'],'普通表单规则');self.assertTrue(decode(raw)['rules'][0]['id'])
    def test_native_schema_upgrade_recovers_legacy_fields_from_canonical_store(self):
        with tempfile.TemporaryDirectory() as folder:
            old=defaults();old['role']['background']='旧版合成背景';old['role']['background_enabled']=True;old['memory']['max_inject']=3
            old['rules']=[{'id':'keep','name':'旧规则','scope':'all','priority':50,'instruction':'旧合成规则','enabled':True}]
            store=Store(Path(folder)/'workbench');store.commit(0,old)
            previous=json.loads(json.dumps(old))
            for key in ('background_enabled','keywords','catchphrases'):previous['role'].pop(key)
            (Path(folder)/'native-form.json').write_text(json.dumps(previous))
            raw=encode(defaults());raw['role']['background']='旧版合成背景'
            native=NativeInstallation(N(get_provider_by_id=lambda key:None),raw,folder)
            try:
                actual=native.store.snapshot()['config'];self.assertEqual(actual['memory']['max_inject'],3);self.assertEqual(actual['rules'],old['rules']);self.assertTrue(actual['role']['background_enabled'])
            finally:native.close()
    def test_provider_picker_reads_only_metadata_and_never_returns_secrets(self):
        p=N(meta=lambda:N(id='fixture',display_name='本机模拟连接'),get_model=lambda:'fixture-model',client=N(api_key='must-not-return',base_url='https://example.invalid/v1',chat=N(completions=N())))
        catalog=provider_catalog(N(get_all_providers=lambda:[p]));self.assertTrue(catalog['items'][0]['compatible']);self.assertNotIn('must-not-return',json.dumps(catalog));self.assertEqual(catalog['items'][0]['id'],'fixture')
        p.client.base_url='https://secret:must-not-return@example.invalid/v1';self.assertEqual(provider_catalog(N(get_all_providers=lambda:[p]))['items'][0]['base_url'],'')


class CompanionRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_learning_switches_stop_actual_writes_and_recall_without_erasing_data(self):
        from agent_workbench.runtime_plugin.main import AgentWorkbench
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'AGENT_WORKBENCH_DATA':folder+'/workbench','AGENT_CORE_DATA':folder+'/core'}):
            store=Store(folder+'/workbench');c=defaults();c['runtime']['enabled']=True;c['features'].update(memory=True,emotion=True,growth=True);store.commit(0,c)
            context=N(persona_manager=N(get_persona_v3_by_id=lambda key:None),send_message=None,platform_manager=N(get_insts=lambda:[]),get_using_provider=lambda **kw:None,get_provider_by_id=lambda key:None)
            plugin=AgentWorkbench(context,{})
            try:
                brain=plugin.brain;brain.record('qq:bot','fixture','source','reader','读者','user','我喜欢研究合成星图')
                rows=[dict(r) for r in brain.pending('fixture')];item={'source_id':rows[0]['id'],'subject_type':'user','subject_id':'reader','field':'hobby','kind':'preference','content':'喜欢研究合成星图','confidence':.9}
                self.assertEqual(brain.save_items(rows,[item]),1);self.assertTrue(brain.recall('qq:bot','fixture','reader','','合成星图'))
                mood=plugin.emotions.state('qq:bot','reader',1000)['self']
                data={'signal':'support','confidence':.9,'salience':.7,'self_delta':{k:.1 if k=='mood' else 0 for k in mood},'social_delta':{'warmth':0,'irritation':0},'relationship_delta':{'trust':0,'affinity':0}}
                plugin.emotions.apply('qq:bot','reader',data,1000)
                emotion_before=[tuple(r) for r in brain.db.execute('SELECT * FROM emotion_self')]
                snap=store.snapshot();snap['config']['features'].update(memory=False,emotion=False,growth=False);store.commit(snap['revision'],snap['config']);plugin.workbench.refresh()
                self.assertEqual(brain.recall('qq:bot','fixture','reader','','合成星图'),[]);self.assertEqual(brain.save_items(rows,[item]),0)
                self.assertEqual(plugin.growth.add('qq:bot','interest','合成兴趣','想了解合成兴趣',origin='fixture',source_id='new'),0)
                plugin.emotions.apply('qq:bot','reader',data,1001)
                self.assertEqual([tuple(r) for r in brain.db.execute('SELECT * FROM emotion_self')],emotion_before)
                self.assertEqual(plugin.emotions.state('qq:bot','reader')['self'],snap['config']['emotion']['baseline'])
                self.assertEqual(brain.db.execute('SELECT count(*) FROM memories WHERE active=1').fetchone()[0],1)
                snap=store.snapshot();snap['config']['features']['memory']=True;store.commit(snap['revision'],snap['config']);plugin.workbench.refresh()
                self.assertTrue(brain.recall('qq:bot','fixture','reader','','合成星图'));self.assertFalse(cfg.enabled('emotion'))
            finally:await plugin.terminate()
