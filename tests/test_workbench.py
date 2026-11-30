from contextlib import closing
from datetime import datetime
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from zoneinfo import ZoneInfo

from agent_workbench.bridge import RuntimeBridge
from agent_workbench.config import defaults, validate
from agent_workbench.server import Auth, Server
from agent_workbench.store import Store, Conflict


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.bridge = RuntimeBridge(self.tmp.name, 'offline-test')

    def tearDown(self):
        self.tmp.cleanup()

    def test_empty_initial_state_has_no_role_example_or_events(self):
        snap = self.store.snapshot()
        self.assertEqual(snap['revision'], 0)
        self.assertFalse(any(snap['config']['role'].values()))
        self.assertFalse(any(snap['config']['features'].values()))
        self.assertEqual(snap['config']['rules'], [])
        self.assertEqual(snap['config']['console']['group_aliases'], {})
        overview = self.store.overview()
        self.assertEqual(overview['counts'], dict(memories=0, interests=0, events=0))
        self.assertEqual(overview['runtimes'], [])
        self.assertEqual(overview['budget']['used_micro'], 0)

    def test_config_commit_is_atomic_versioned_and_not_falsely_applied(self):
        config = defaults()
        config['role']['name'] = '测试角色'
        self.store.commit(0, config)
        self.assertEqual(self.store.snapshot()['config']['role']['name'], '测试角色')
        self.assertEqual(self.store.audit()[0]['revision'], 1)
        self.assertEqual(self.bridge.read_config()['revision'], 1)
        self.assertEqual(self.store.overview()['runtimes'], [])
        self.bridge.acknowledge(1, {'memory': True})
        self.assertTrue(self.store.overview()['runtimes'][0]['config_applied'])
        config['role']['name'] = '修改后的测试角色'
        self.store.commit(1, config)
        self.assertFalse(self.store.overview()['runtimes'][0]['config_applied'])
        with self.assertRaises(ValueError):
            self.bridge.acknowledge(1)
        with self.assertRaises(Conflict):
            self.store.commit(1, config)
        self.assertEqual(len(self.store.audit()), 2)

    def test_runtime_heartbeat_expires_and_supported_status_only(self):
        self.bridge.acknowledge(0, {'bilibili': False}, 'paused')
        self.assertTrue(self.store.overview()['runtimes'][0]['online'])
        self.assertFalse(self.store.overview(time.time()+100)['runtimes'][0]['online'])
        with self.assertRaises(ValueError):
            self.bridge.acknowledge(0, {'memory': 'yes'})

    def test_actual_record_bridge_and_request_deduplication(self):
        self.bridge.memory('m1', 'test-subject', '临时测试内容', 'test-source')
        self.bridge.interest('i1', '测试主题', '仅用于验证接口', 'test-source')
        self.bridge.event('e1', 'bilibili', '模拟事件', '模拟内容')
        self.bridge.event('e1', 'bilibili', '重复事件')
        self.bridge.record_usage('r1', 'bilibili', 1234)
        self.bridge.record_usage('r1', 'bilibili', 9999)
        self.assertEqual(self.store.overview()['counts'], dict(memories=1, interests=1, events=1))
        self.assertEqual(self.store.overview()['budget']['used_micro'], 1234)
        self.assertEqual(self.store.events()[0]['title'], '模拟事件')
        self.assertEqual(self.store.memories()[0]['source'], 'test-source')

    def test_daily_budget_timezone_boundary_keeps_history(self):
        config = defaults()
        config['budget'].update(timezone='Asia/Tokyo', daily_limit=7)
        self.store.commit(0, config)
        midnight = datetime(2026, 11, 30, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()
        self.bridge.record_usage('before', 'bilibili', 1000, midnight-1)
        self.bridge.record_usage('after', 'web_search', 2500, midnight)
        current = self.store.overview(midnight+1)['budget']
        self.assertEqual(current['used_micro'], 2500)
        self.assertEqual(current['remaining_micro'], 6997500)
        self.assertEqual(self.store.rows('SELECT count(*) n FROM usage')[0]['n'], 2)

    def test_rules_have_stable_priority_scope_and_disabled_filtering(self):
        config = defaults()
        config['rules'] = [dict(id=i, name=i, scope=s, priority=p, instruction='测试规则', enabled=e)
                           for i,s,p,e in [('a','all',30,True),('b','private',90,True),('c','group',90,True),('d','all',90,False)]]
        self.store.commit(0, config)
        snap = self.bridge.read_config()
        self.assertEqual([r['id'] for r in self.bridge.rules_for(snap,'private')], ['b','a'])
        self.assertEqual([r['id'] for r in self.bridge.rules_for(snap,'group')], ['c','a'])

    def test_unknown_fields_and_bad_secret_entry_are_rejected(self):
        config = defaults(); config['model']['api_key_env'] = 'sk-actual-value'
        with self.assertRaises(ValueError): validate(config)
        config = defaults(); config['role']['unknown'] = 'x'
        with self.assertRaises(ValueError): validate(config)
        config = defaults(); config['features']['comments'] = True
        with self.assertRaises(ValueError): validate(config)
        config = defaults(); config['budget']['daily_limit'] = float('nan')
        with self.assertRaises(ValueError): validate(config)
        with self.assertRaises(ValueError): self.bridge.event('unsafe','test','test',url='javascript:alert(1)')


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(self.tmp.name)
        self.key = 'test-only-local-key-'+'x'*32
        self.auth = Auth(self.key)
        self.server = Server(('127.0.0.1',0), self.store, self.auth)
        self.thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(); self.tmp.cleanup()

    def request(self, path, body=None, headers=None, raw=None):
        conn = HTTPConnection('127.0.0.1',self.server.server_address[1],timeout=3)
        headers = dict(headers or {})
        if body is not None or raw is not None:headers['Content-Type']='application/json'
        conn.request('POST' if body is not None or raw is not None else 'GET',path,
                     raw if raw is not None else json.dumps(body) if body is not None else None,headers)
        response = conn.getresponse(); data = response.read()
        try:value=json.loads(data)
        except ValueError:value=data
        result = response.status,dict(response.getheaders()),value
        conn.close();return result

    def login(self):
        status,headers,data=self.request('/api/login',dict(key=self.key))
        self.assertEqual(status,200)
        return {'Cookie':headers['Set-Cookie'].split(';')[0],'X-CSRF-Token':data['csrf']}

    def preview(self, headers, config=None, revision=0):
        config=config or defaults();config['role']['name']='测试名称'
        status,_,data=self.request('/api/config/preview',dict(revision=revision,config=config),headers)
        self.assertEqual(status,200,data);return data

    def test_auth_origin_csrf_and_private_state_are_protected(self):
        for path in ['/api/config','/api/overview','/api/memories','/api/interests','/api/events','/api/audit']:
            self.assertEqual(self.request(path)[0],401)
        self.assertEqual(self.request('/api/login',dict(key='wrong'))[0],403)
        headers=self.login()
        self.assertEqual(self.request('/api/config',headers=headers)[0],200)
        self.assertEqual(self.request('/api/config',headers={**headers,'Host':'evil.invalid'})[0],403)
        self.assertEqual(self.request('/api/config/preview',dict(revision=0,config=defaults()),{**headers,'Origin':'https://evil.invalid'})[0],403)
        self.assertEqual(self.request('/api/config/preview',dict(revision=0,config=defaults()),{'Cookie':headers['Cookie']})[0],403)
        self.assertEqual(self.request('/../access-key.txt',headers=headers)[0],404)
        self.assertEqual(self.request('/api/config/preview',headers=headers,raw='{"config":NaN}')[0],400)

    def test_mapped_local_port_keeps_host_and_origin_checks(self):
        self.server.local_port=16490
        headers={'Host':'127.0.0.1:16490','Origin':'http://127.0.0.1:16490'}
        status,response,_=self.request('/api/login',dict(key=self.key),headers)
        self.assertEqual(status,200)
        cookie=response['Set-Cookie'].split(';')[0]
        self.assertEqual(self.request('/api/config',headers={**headers,'Cookie':cookie})[0],200)
        self.assertEqual(self.request('/api/config',headers={**headers,'Cookie':cookie,'Host':'127.0.0.1:16491'})[0],403)
        self.assertEqual(self.request('/api/config',headers={**headers,'Cookie':cookie,'Origin':'http://127.0.0.1:16491'})[0],403)

    def test_preview_does_not_mutate_commit_requires_fresh_key_and_is_one_use(self):
        headers=self.login();draft=self.preview(headers)
        self.assertEqual(self.store.snapshot()['revision'],0)
        self.assertEqual(self.store.audit(),[])
        payload=dict(token=draft['token'],confirm=True,key='wrong')
        self.assertEqual(self.request('/api/config/commit',payload,headers)[0],403)
        payload['key']=self.key
        self.assertEqual(self.request('/api/config/commit',payload,headers)[0],200)
        self.assertEqual(self.store.snapshot()['revision'],1)
        self.assertEqual(self.request('/api/config/commit',payload,headers)[0],400)
        self.assertNotIn(self.key,str(self.store.audit()))

    def test_cross_session_expired_and_stale_drafts_are_rejected(self):
        a,b=self.login(),self.login();draft=self.preview(a)
        payload=dict(token=draft['token'],confirm=True,key=self.key)
        self.assertEqual(self.request('/api/config/commit',payload,b)[0],400)
        self.store.commit(0,{**defaults(),'console':dict(title='测试控制台',group_aliases={})})
        self.assertEqual(self.request('/api/config/commit',payload,a)[0],409)
        draft=self.preview(a,revision=1)
        self.server.drafts[draft['token']]['expires']=time.time()-1
        payload['token']=draft['token']
        self.assertEqual(self.request('/api/config/commit',payload,a)[0],400)

    def test_cookie_security_static_csp_and_session_logout(self):
        self.server.public_origin='https://agent.example.invalid'
        status,headers,_=self.request('/api/login',dict(key=self.key),{'Origin':self.server.public_origin})
        self.assertEqual(status,200)
        for flag in ['HttpOnly','SameSite=Strict','Secure']:self.assertIn(flag,headers['Set-Cookie'])
        _,headers,page=self.request('/')
        self.assertIn("frame-ancestors 'none'",headers['Content-Security-Policy'])
        self.assertEqual(headers['Cache-Control'],'no-store')
        self.assertNotIn(self.key.encode(),page)
        self.server.public_origin=''
        headers=self.login()
        self.assertEqual(self.request('/api/logout',{},headers)[0],200)
        self.assertEqual(self.request('/api/config',headers=headers)[0],401)


if __name__ == '__main__':
    unittest.main()
