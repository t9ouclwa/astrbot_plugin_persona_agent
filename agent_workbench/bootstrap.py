"""Install only bundled source into a new, project-owned AstrBot root."""
import argparse
from copy import deepcopy
from importlib import resources
import json,os,shutil,time,uuid
from pathlib import Path

PLUGIN='astrbot_plugin_agent_workbench'
MARKER='.agent-workbench-managed'


def install(root,port=6205,container=False):
    root=Path(root).resolve()
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    if any(root.iterdir()) and not (root/MARKER).is_file():
        raise ValueError('目标目录不是本项目创建的独立实例，拒绝覆盖；请选择一个新的空目录')
    (root/MARKER).write_text(json.dumps({'project':'agent-workbench','version':'0.4.0'}))
    (root/'.astrbot').touch()
    plugins=root/'data/plugins';plugins.mkdir(parents=True,exist_ok=True)
    destination=plugins/PLUGIN;stage=plugins/('.workbench-stage-'+uuid.uuid4().hex)
    stage.mkdir()
    with resources.as_file(resources.files(__package__)) as source:
        shutil.copytree(source,stage/'agent_workbench',ignore=shutil.ignore_patterns('__pycache__','*.pyc','.DS_Store'))
        from .plugin_entry import render_entry
        (stage/'main.py').write_text(render_entry(source/'runtime_plugin/main.py'))
        for name in ('metadata.yaml','_conf_schema.json'):
            shutil.copyfile(source/'runtime_plugin'/name,stage/name)
    if destination.exists():
        backups=root/'data/plugin-source-backups';backups.mkdir(exist_ok=True)
        destination.rename(backups/(PLUGIN+'-'+uuid.uuid4().hex))
    stage.rename(destination)
    config_file=root/'data/cmd_config.json'
    if not config_file.exists():
        previous=Path.cwd()
        try:
            os.chdir(root)
            from astrbot.core.config.default import DEFAULT_CONFIG
            config=deepcopy(DEFAULT_CONFIG)
        finally:os.chdir(previous)
        config['platform']=[];config['provider']=[];config['provider_sources']=[]
        config['admins_id']=[];config['disable_metrics']=True
        config['dashboard']['host']='0.0.0.0' if container else '127.0.0.1'
        config['dashboard']['port']=port
        config_file.write_text(json.dumps(config,ensure_ascii=False,indent=2))
        config_file.chmod(0o600)
    return {'root':str(root),'plugin':str(destination),'version':'0.4.0'}


def main():
    parser=argparse.ArgumentParser(description='安装完整通用主插件到独立 AstrBot 实例')
    parser.add_argument('--astrbot-root',required=True)
    parser.add_argument('--port',type=int,default=6205)
    args=parser.parse_args();os.umask(0o077)
    print(json.dumps(install(args.astrbot_root,args.port,os.environ.get('AGENT_CONTAINER')=='1'),ensure_ascii=False))


if __name__=='__main__':main()
