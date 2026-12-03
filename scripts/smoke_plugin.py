"""Install the release ZIP in a disposable, empty AstrBot and verify loading."""
import argparse,json,os,signal,socket,subprocess,sys,tempfile,time,urllib.request,urllib.error,urllib.parse,zipfile,shutil
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agent_workbench.bootstrap import install,PLUGIN as LEGACY
from agent_workbench.native import PLUGIN
from agent_workbench.store import Store
from scripts.package_plugin import package


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--zip');args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='persona-agent-market-') as folder:
        root=Path(folder)/'astrbot';root.mkdir()
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        install(root,port)
        from astrbot.dashboard.password_state import set_dashboard_password_hashes
        config_path=root/'data/cmd_config.json'
        temporary_config=json.loads(config_path.read_text())
        temporary_config['dashboard']['username']='fixture-admin'
        set_dashboard_password_hashes(temporary_config,'SyntheticFixture123!')
        config_path.write_text(json.dumps(temporary_config))
        shutil.rmtree(root/'data/plugins'/LEGACY)
        archive=Path(args.zip).resolve() if args.zip else Path(folder)/'plugin.zip'
        if not args.zip:package(archive)
        target=(root/'data/plugins').resolve()
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                resolved=(target/name).resolve()
                if not resolved.is_relative_to(target) or not name.startswith(PLUGIN+'/'):raise ValueError('插件 ZIP 路径不正确')
            z.extractall(target)
        env={k:v for k,v in os.environ.items() if not k.startswith('AGENT_')}
        env['PYTHONUNBUFFERED']='1'
        log=Path(folder)/'startup.log'
        command=[sys.executable,'-c',f"import sys;sys.modules['agent_workbench']=None;from astrbot.cli.commands import run;run.main(args=['--port','{port}'],standalone_mode=True)"]
        process=None;result=None
        with log.open('wb') as out:
            process=subprocess.Popen(command,cwd=root,env=env,stdout=out,stderr=subprocess.STDOUT)
            try:
                end=time.monotonic()+75
                data=root/'data/plugin_data'/PLUGIN
                while time.monotonic()<end:
                    if process.poll() is not None:raise RuntimeError('市场插件测试实例提前退出')
                    if (data/'workbench/workbench.sqlite3').is_file():
                        store=Store(data/'workbench');view=store.overview();snap=store.snapshot()['config']
                        if view['runtimes'] and view['runtimes'][0]['config_applied']:
                            try:
                                with urllib.request.urlopen(f'http://127.0.0.1:{port}/',timeout=2) as response:assert response.status==200
                            except OSError:
                                time.sleep(.25);continue
                            cfg=json.loads((root/'data/cmd_config.json').read_text(encoding='utf-8-sig'))
                            assert not cfg['provider'] and not cfg['platform'] and not cfg['provider_sources']
                            assert snap['runtime']=={'enabled':False,'mode':'mock'} and not any(snap['role'].values())
                            assert not any(snap['features'].values()) and not store.rows('SELECT id FROM budget_calls')
                            form=json.loads((root/f'data/config/{PLUGIN}_config.json').read_text(encoding='utf-8-sig'))
                            assert form['budget']['cost_limit_enabled'] and not form['budget']['token_limit_enabled']
                            assert not (data/'core/bilibili-private/owner.json').exists()
                            result={'zip_installed':True,'independent_of_top_level_package':True,'native_schema_loaded':True,'runtime_config_applied':True,
                                'astrbot_http':200,'persona_empty':True,'model_calls':0,'qq_platforms':0,'bilibili_accounts':0}
                            def api(path,body=None,token=None):
                                headers={'Content-Type':'application/json'}
                                if token:headers['Authorization']='Bearer '+token
                                request=urllib.request.Request(f'http://127.0.0.1:{port}'+path,data=None if body is None else json.dumps(body).encode(),headers=headers)
                                with urllib.request.urlopen(request,timeout=10) as response:value=json.load(response)
                                return value['data'] if value.get('status')=='ok' and 'data' in value else value
                            login=api('/api/v1/auth/login',{'username':'fixture-admin','password':'SyntheticFixture123!'})
                            token=login['token'];endpoint='/api/v1/plugins/extensions/'+PLUGIN+'/console'
                            try:api(endpoint+'?path=%2Fapi%2Fconfig')
                            except urllib.error.HTTPError as error:assert error.code==401
                            else:raise AssertionError('插件接口未要求登录')
                            entry=api('/api/v1/plugins/'+PLUGIN+'/views/console',token=token)
                            content_path=entry['content_path']
                            with urllib.request.urlopen(f'http://127.0.0.1:{port}'+content_path,timeout=5) as response:
                                html=response.read().decode();assert '配置向导' in html and 'bridge-sdk.js' in html
                            for asset in ('app.js','studio.mjs','record-view.mjs','style.css','studio.css'):
                                url=urllib.parse.urljoin(f'http://127.0.0.1:{port}'+content_path,asset)
                                with urllib.request.urlopen(url,timeout=5) as response:
                                    text=response.read().decode();assert response.status==200 and '<!doctype html>' not in text.lower()
                                    if asset=='studio.mjs':assert '人格设置' in text and '确认配置' in text
                                    if asset=='record-view.mjs':assert 'growthTopics' in text and 'imageTopics' in text and 'researchTopics' in text
                            providers=api(endpoint+'?path=%2Fapi%2Fproviders',token=token)
                            assert providers=={'items':[],'local_only':True}
                            current=api(endpoint+'?path=%2Fapi%2Fconfig',token=token)
                            current['config']['console']['title']='合成安装验证'
                            current['config']['role']['keywords']=['合成验证']
                            current['config']['role']['catchphrases']=[{'text':'合成用语','emotion':'亲近','context':'验证场景'}]
                            draft=api(endpoint,{'path':'/api/config/preview','body':current},token)
                            api(endpoint,{'path':'/api/config/commit','body':{'token':draft['token'],'confirm':True}},token)
                            native_form=json.loads((root/f'data/config/{PLUGIN}_config.json').read_text(encoding='utf-8-sig'))
                            assert native_form['console']['title']=='合成安装验证'
                            assert native_form['role']['keywords']==['合成验证']
                            assert native_form['role']['catchphrases'][0]['emotion']=='亲近'
                            assert not native_form['features']['memory'] and not native_form['runtime']['enabled']
                            assert not store.rows('SELECT id FROM budget_calls')
                            result.update(authenticated_plugin_view=True,unauthenticated_api_denied=True,console_to_native_config_synced=True,wizard_assets_loaded=True,grouped_record_assets_loaded=True,structured_persona_synced=True,provider_catalog_local_only=True)
                            break
                    time.sleep(.25)
                if result is None:raise RuntimeError('市场插件加载未在预期时间内完成')
            except BaseException:
                shutil.copyfile(log,'/tmp/persona-agent-market-smoke-failure.log');raise
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
                    try:process.wait(timeout=25)
                    except subprocess.TimeoutExpired:process.kill();process.wait();raise RuntimeError('测试实例未正常停止')
            result['process_stopped']=process.returncode==0
            if not result['process_stopped']:raise RuntimeError('测试实例退出码异常')
        print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':main()
