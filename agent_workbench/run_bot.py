"""Start the official framework with an isolated, newly installed plugin."""
import argparse
import os
from pathlib import Path
from .bootstrap import install,PLUGIN


def main():
    parser=argparse.ArgumentParser(description='启动独立 Agent 主插件运行端')
    parser.add_argument('--data',default='runtime')
    parser.add_argument('--port',type=int,default=6205)
    args=parser.parse_args();os.umask(0o077)
    data=Path(args.data).resolve();root=data/'astrbot'
    os.environ['AGENT_WORKBENCH_DATA']=str(data/'workbench')
    os.environ['AGENT_CORE_DATA']=str(root/'data/plugin_data'/PLUGIN)
    install(root,args.port,os.environ.get('AGENT_CONTAINER')=='1')
    from .environment_provider import configure_provider
    configure_provider(root,data/'workbench')
    os.chdir(root)
    from astrbot.cli.commands import run
    run.main(args=['--port',str(args.port)],standalone_mode=True)


if __name__=='__main__':main()
