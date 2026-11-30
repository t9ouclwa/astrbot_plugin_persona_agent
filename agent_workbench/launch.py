"""One command starts the two independent local services for a new deployment."""
import argparse,os,signal,subprocess,sys
from pathlib import Path
from .bootstrap import PLUGIN


def main():
    parser=argparse.ArgumentParser(description='启动完整 Agent 与管理控制台')
    parser.add_argument('--data',default='runtime')
    parser.add_argument('--console-port',type=int,default=6190)
    parser.add_argument('--bot-port',type=int,default=6205)
    parser.add_argument('--console-host-port',type=int,default=0)
    parser.add_argument('--public-origin',default='')
    args=parser.parse_args();os.umask(0o077)
    def stop_signal(_signal,_frame):raise KeyboardInterrupt
    signal.signal(signal.SIGTERM,stop_signal)
    root=Path(args.data).resolve();core=root/'astrbot/data/plugin_data'/PLUGIN
    env=dict(os.environ)
    env['AGENT_WORKBENCH_DATA']=str(root/'workbench');env['AGENT_CORE_DATA']=str(core)
    command=[sys.executable,'-m','agent_workbench.server','--data',str(root/'workbench'),'--core-data',str(core),'--port',str(args.console_port)]
    if env.get('AGENT_CONTAINER')=='1':command+=['--bind','0.0.0.0']
    if args.public_origin:command+=['--public-origin',args.public_origin]
    if args.console_host_port:command+=['--local-port',str(args.console_host_port)]
    console=subprocess.Popen(command,env=env)
    bot=None
    try:
        bot=subprocess.Popen([sys.executable,'-m','agent_workbench.run_bot','--data',str(root),'--port',str(args.bot_port)],env=env)
        while True:
            try:code=bot.wait(timeout=1)
            except subprocess.TimeoutExpired:
                if console.poll() is not None:raise RuntimeError('console_exited')
                continue
            if code:raise SystemExit(code)
            break
    except KeyboardInterrupt:pass
    finally:
        for child in (bot,console):
            if child and child.poll() is None:
                child.send_signal(signal.SIGINT)
                try:child.wait(timeout=15)
                except subprocess.TimeoutExpired:child.kill();child.wait()


if __name__=='__main__':main()
