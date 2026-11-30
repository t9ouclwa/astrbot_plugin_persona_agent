"""Build a source-only, market-layout plugin. No runtime directory is included."""
import argparse,hashlib,json,sys,zipfile
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agent_workbench.plugin_entry import render_entry
from agent_workbench.native_config import schema
from scripts.package_source import sources


def generated(root=ROOT):
    html=(root/'agent_workbench/static/index.html').read_text()
    html=html.replace('href="/style.css"','href="./style.css"').replace('href="/studio.css"','href="./studio.css"').replace('src="/app.js"','src="./app.js"')
    generated={'main.py':render_entry(root/'agent_workbench/runtime_plugin/main.py').encode(),
        '_conf_schema.json':(json.dumps(schema(),ensure_ascii=False,indent=2)+'\n').encode(),
        'views/console/index.html':html.encode(),
        'views/console/app.js':(root/'agent_workbench/static/app.js').read_bytes(),
        'views/console/style.css':(root/'agent_workbench/static/style.css').read_bytes()}
    for name in ('studio.mjs','studio.css'):generated['views/console/'+name]=(root/'agent_workbench/static'/name).read_bytes()
    return generated


def materialize(check=False,root=ROOT):
    for name,content in generated(root).items():
        path=root/name
        if check:
            if not path.is_file() or path.read_bytes()!=content:raise ValueError('生成文件需要更新：'+name)
        else:path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(content)


def package(output,root=ROOT):
    materialize(check=True,root=root)
    top={'main.py','metadata.yaml','_conf_schema.json','requirements.txt','README.md','LICENSE','THIRD_PARTY_NOTICES.md','.gitignore'}
    documentation={'docs/PLUGIN_GUIDE.md','docs/PLUGIN_ARCHITECTURE.md','docs/PLUGIN_VERIFICATION.json','docs/assets/FONT-LICENSE.md','docs/assets/persona-agent-architecture.png','docs/assets/persona-agent-architecture.svg','docs/assets/persona-agent-architecture.pdf'}
    files=[(name,data) for name,data in sources(root) if name in top or name in documentation or name.startswith(('agent_workbench/','views/','.astrbot-plugin/'))]
    readme=root/'docs/PLUGIN_README.md'
    if readme.is_file():
        text=readme.read_text().replace('](assets/','](docs/assets/').replace('](PLUGIN_','](docs/PLUGIN_').replace('](../THIRD_PARTY_NOTICES.md)','](THIRD_PARTY_NOTICES.md)')
        files=[(name,text.encode() if name=='README.md' else data) for name,data in files]
    manifest={n:hashlib.sha256(b).hexdigest() for n,b in files}
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for name,data in files+[('SOURCE_MANIFEST.json',json.dumps(manifest,sort_keys=True).encode())]:
            info=zipfile.ZipInfo('astrbot_plugin_persona_agent/'+name,(1980,1,1,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o100644<<16
            archive.writestr(info,data)
    size=output.stat().st_size
    if size>16*1024*1024:raise ValueError('插件超过 AstrBot 市场的 16 MB 限制')
    return {'files':len(files),'zip_bytes':size,'sha256':hashlib.sha256(output.read_bytes()).hexdigest(),'archive':str(output)}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--generate',action='store_true');parser.add_argument('--check',action='store_true');parser.add_argument('--output');args=parser.parse_args()
    materialize(check=not args.generate)
    if args.output:print(json.dumps(package(args.output),ensure_ascii=False))
