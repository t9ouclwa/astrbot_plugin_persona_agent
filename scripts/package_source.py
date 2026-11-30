"""Build a source-only archive from an explicit allowlist, without runtime data."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TOP = {'.gitignore', 'pyproject.toml', 'README.md', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'Dockerfile', 'compose.yaml', '.dockerignore', '.env.example', 'requirements-runtime.lock', 'main.py', 'metadata.yaml', '_conf_schema.json', 'requirements.txt'}
TREES = {'agent_workbench', 'tests', 'docs', 'scripts', 'views', '.astrbot-plugin'}
EXTENSIONS = {'.py', '.js', '.css', '.html', '.md', '.mjs', '.json', '.yaml', '.yml'}
DOC_ASSETS = {'docs/assets/persona-agent-architecture.png', 'docs/assets/persona-agent-architecture.svg', 'docs/assets/persona-agent-architecture.pdf',
              'docs/assets/flow-memory.png', 'docs/assets/flow-memory.svg', 'docs/assets/flow-memory.pdf',
              'docs/assets/flow-bilibili.png', 'docs/assets/flow-bilibili.svg', 'docs/assets/flow-bilibili.pdf',
              'docs/assets/flow-budget.png', 'docs/assets/flow-budget.svg', 'docs/assets/flow-budget.pdf',
              'docs/assets/console-persona.jpg', 'docs/assets/console-memory.jpg', 'docs/assets/console-bilibili.jpg', 'docs/assets/console-budget.jpg'}
PRIVATE_PARTS = {'runtime', 'private', 'backups', '.git', '__pycache__', '.venv', 'bilibili-private', 'bilibili-media', 'bilibili-montages', 'bilibili-sources'}
SECRET = re.compile(r'(?:sk-[A-Za-z0-9_-]{24,}|(?:SESSDATA|bili_jct)\s*[=:]\s*[A-Za-z0-9%_-]{8,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)')


def sources(root=ROOT):
    chosen=[]
    for file in sorted(root.rglob('*')):
        relative=file.relative_to(root)
        if file.is_symlink():
            raise ValueError('源码目录中不能包含符号链接：'+str(relative))
        if not file.is_file() or PRIVATE_PARTS.intersection(relative.parts):
            continue
        if len(relative.parts)==1:
            include=file.name in TOP
        else:
            include=(relative.parts[0] in TREES or relative.as_posix()=='.github/workflows/ci.yml') and (file.suffix in EXTENSIONS or file.name in {'LICENSE','OUTPUT_SANITIZER_LICENSE','WHALE_LICENSE'})
        include = include or relative.as_posix() in DOC_ASSETS
        if not include:
            continue
        payload=file.read_bytes()
        if SECRET.search(payload.decode('utf8',errors='ignore' if relative.as_posix() in DOC_ASSETS and file.suffix in {'.png','.pdf','.jpg'} else 'strict')):
            raise ValueError('源码中检测到疑似凭据：'+str(relative))
        chosen.append((relative.as_posix(),payload))
    if not {'README.md','agent_workbench/server.py','agent_workbench/static/app.js'} <= {n for n,_ in chosen}:
        raise ValueError('源码文件不完整')
    return chosen


def package(output, root=ROOT):
    files=sources(root)
    manifest={name:hashlib.sha256(payload).hexdigest() for name,payload in files}
    output=Path(output).resolve();output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
        for name,payload in files+[('SOURCE_MANIFEST.json',json.dumps(manifest,ensure_ascii=False,indent=2).encode())]:
            info=zipfile.ZipInfo('agent-workbench/'+name,(1980,1,1,0,0,0))
            info.compress_type=zipfile.ZIP_DEFLATED;info.external_attr=0o100644<<16
            archive.writestr(info,payload)
    return {'files':len(files),'archive':str(output),'sha256':hashlib.sha256(output.read_bytes()).hexdigest()}


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--output',required=True);args=parser.parse_args()
    print(json.dumps(package(args.output),ensure_ascii=False))
