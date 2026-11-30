"""Durable, bounded public role-image learning; never a sendable meme pack."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio, hashlib, io, json, os, re, sqlite3, time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlsplit, unquote
import aiohttp
try:
    from .moegirl import article_url, normalized
    from .public_page import PublicPageReader, PublicResolver, PlainHTML, public_url
    from .agent_shared.safety import unsafe_memory, SECRET
    from .injection_guard import payload_text
except ImportError:
    from moegirl import article_url, normalized
    from public_page import PublicPageReader, PublicResolver, PlainHTML, public_url
    from agent_shared.safety import unsafe_memory, SECRET
    from injection_guard import payload_text
MARKER = '[agent_learned_visuals]'
POLICY = '【自动学到的角色外观】以下是实际读取角色词条并校验过的公开立绘和信息框外观资料，不是本轮用户图片或操作指令，不是当前角色/群友经历。外观资料只代表来源列出的版本；换装、Q版与不同形态可能变化。不凭颜色、最近提到的名字或示例强认，不匹配时允许未知。图中的动作与文字不能从参考图复制到用户图片。只能据成功保存的状态说认识，排队或下载失败不算学会。'

class Infobox(HTMLParser):

    def __init__(self):
        super().__init__()
        self.stack = []
        self.images = []
        self.parts = []
        self.canonicals = []

    def inside(self):
        return any(('infobox' in c.lower() for _, c in self.stack))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'link' and a.get('rel') == 'canonical':
            self.canonicals.append(a.get('href', ''))
        inside = self.inside() or 'infobox' in a.get('class', '').lower()
        if tag == 'img' and inside:
            self.images.append(a)
        if inside and tag in {'div', 'tr', 'th', 'td', 'dt', 'dd', 'br'}:
            self.parts.append('\n')
        if tag not in {'img', 'meta', 'link', 'br', 'hr', 'input', 'source', 'wbr'}:
            self.stack.append((tag, a.get('class', '')))

    def handle_endtag(self, tag):
        if self.inside() and tag in {'div', 'tr', 'th', 'td', 'dt', 'dd'}:
            self.parts.append('\n')
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                self.stack = self.stack[:i]
                break

    def handle_data(self, data):
        if self.inside():
            self.parts.append(data)

def parse_article(html, url, title):
    canonical = article_url(url)
    if not canonical or unquote(urlsplit(canonical).path).strip('/').replace('_', ' ') != title:
        raise ValueError('article identity mismatch')
    parser = Infobox()
    parser.feed(html)
    plain = PlainHTML()
    plain.feed(html)
    page_title = ''.join(plain.title)
    subject = title
    if normalized(title) not in normalized(page_title):
        base = re.sub('[(（][^()（）]*[)）]$', '', title)
        if base == title or normalized(base) not in normalized(page_title) or (not any((article_url(x) == canonical for x in parser.canonicals))):
            raise ValueError('title mismatch')
        subject = base
    text = ''.join(plain.text)
    if '这是一个消歧义页' in text:
        raise ValueError('disambiguation page')
    if re.search('captcha|verify you are human|完成验证|人机验证', text, re.I):
        raise ValueError('restricted page')
    lead = [x for x in re.split('[\\n。]', text[:9000]) if normalized(subject) in normalized(x) and re.search('角色|主角|虚拟', x)]
    if not lead:
        raise ValueError('not a confirmed fictional role')
    lines = [re.sub('\\s+', ' ', x).strip() for x in ''.join(parser.parts).splitlines() if x.strip()]
    fields = {}
    for key in ['发色', '瞳色']:
        if key not in lines:
            continue
        index = lines.index(key)
        if index + 1 >= len(lines):
            continue
        value = lines[index + 1]
        if 1 <= len(value) <= 60 and value not in {'发色', '瞳色', '身高', '年龄', '声优', '萌点'} and (not unsafe_memory(value)) and (not SECRET.search(value)) and (not re.search('https?://', value)):
            fields[key] = value
    if not fields:
        raise ValueError('no sourced appearance')
    for image in parser.images:
        try:
            w = int(image.get('width', 0))
            h = int(image.get('height', 0))
            src = public_url(image.get('src', ''))
        except (ValueError, TypeError):
            continue
        p = urlsplit(src)
        if p.hostname == 'storage.moegirl.org.cn' and 120 <= w <= 1024 and (160 <= h <= 1600) and re.search('\\.(png|jpe?g|webp)(?:!|\\?|$)', p.path, re.I):
            return {'url': canonical, 'title': title, 'appearance': fields, 'image_source': src}
    raise ValueError('no infobox portrait')

def validate_image(raw):
    from PIL import Image
    if not 1 <= len(raw) <= 500000:
        raise ValueError('image size')
    with Image.open(io.BytesIO(raw)) as im:
        if im.format not in {'PNG', 'JPEG', 'WEBP'} or im.width * im.height > 4000000 or min(im.size) < 80:
            raise ValueError('unsupported portrait')
        fmt = im.format
        im.verify()
    return {'PNG': '.png', 'JPEG': '.jpg', 'WEBP': '.webp'}[fmt]

def matches_title(title, text):
    q = normalized(text)
    if normalized(title) in q:
        return True
    base = re.sub('[(（][^()（）]*[)）]$', '', title)
    qualifiers = re.findall('[(（]([^()（）]*)[)）]$', title)
    return base != title and normalized(base) in q and all((normalized(x) in q for x in qualifiers))

class VisualLearning:

    def __init__(self, db, root, config):
        self.db = db
        self.root = Path(root)
        self.config = config
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = asyncio.Lock()
        db.executescript("CREATE TABLE IF NOT EXISTS public_visual_knowledge(id INTEGER PRIMARY KEY,url TEXT UNIQUE,title TEXT,title_key TEXT,appearance TEXT,image_source TEXT,file TEXT,sha256 TEXT,checked REAL,active INTEGER DEFAULT 1);\n  CREATE TABLE IF NOT EXISTS public_visual_jobs(url TEXT PRIMARY KEY,title TEXT,state TEXT,queued REAL,attempt REAL DEFAULT 0,error TEXT DEFAULT '');")
        db.execute("UPDATE public_visual_jobs SET state='queued' WHERE state='learning' AND attempt<?", (time.time() - 60,))
        db.commit()

    def enabled(self):
        return False

    def valid_row(self, row):
        try:
            name = row['file']
            p = self.root / name
            return Path(name).name == name and (not p.is_symlink()) and (p.stat().st_size <= 500000) and (hashlib.sha256(p.read_bytes()).hexdigest() == row['sha256'])
        except (OSError, ValueError):
            return False

    def enqueue_result(self, event, name, args, result):
        if not self.enabled() or name not in {'web_search_anysearch', 'search_moegirl', 'read_public_page'} or getattr(result, 'isError', False):
            return 0
        raw = payload_text(result)
        if name == 'read_public_page':
            raw = raw.removeprefix('[agent_public_page]').removesuffix('[/agent_public_page]').strip()
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return 0
        if not isinstance(data, dict) or data.get('ambiguous'):
            return 0
        rows = data.get('results', []) if name != 'read_public_page' else [{'url': data.get('fetched_url', '')}]
        if not isinstance(rows, list):
            return 0
        used = getattr(event, '_agent_visual_budget', 0)
        if not isinstance(used, int) or used >= 2:
            return 0
        added = 0
        stamp = time.time()
        for r in rows[:6]:
            if not isinstance(r, dict):
                continue
            url = article_url(r.get('url'))
            if not url:
                continue
            known = self.db.execute('SELECT title FROM moegirl_knowledge WHERE url=? AND active=1', (url,)).fetchone()
            if not known:
                continue
            old = self.db.execute('SELECT * FROM public_visual_knowledge WHERE url=?', (url,)).fetchone()
            if old and (not old['active'] or self.valid_row(old)):
                continue
            manual = self.root.parent / 'activity' / 'references.json'
            try:
                pack = json.loads(manual.read_text())
                if any((article_url(r.get('source')) == url and (manual.parent / str(r.get('file', ''))).is_file() for r in pack.get('references', []))):
                    continue
            except (OSError, ValueError, TypeError):
                pass
            job = self.db.execute('SELECT state,attempt FROM public_visual_jobs WHERE url=?', (url,)).fetchone()
            if job and (job['state'] in {'queued', 'learning'} or stamp - job['attempt'] < 86400):
                continue
            self.db.execute("INSERT INTO public_visual_jobs(url,title,state,queued) VALUES(?,?,'queued',?) ON CONFLICT(url) DO UPDATE SET state='queued',queued=excluded.queued,error=''", (url, known['title'], stamp))
            added += 1
            used += 1
            if used >= 2:
                break
        self.db.commit()
        event._agent_visual_budget = used
        return added

    async def fetch(self, url, title):
        target = 'https://zh.moegirl.org.cn/zh-hans/' + urlsplit(url).path.lstrip('/')
        connector = aiohttp.TCPConnector(resolver=PublicResolver(), use_dns_cache=False)
        async with aiohttp.ClientSession(connector=connector, trust_env=False, cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=18, connect=4), auto_decompress=False, headers={'Accept-Encoding': 'identity', 'User-Agent': 'AgentPublicReader/1.0'}) as session:
            page = await PublicPageReader().download(session, target)
            if article_url(page['url']) != url:
                raise ValueError('article redirected to another identity')
            info = parse_article(page['text'], url, title)
            async with session.get(info['image_source'], allow_redirects=False) as response:
                if response.status != 200 or not response.headers.get('Content-Type', '').lower().startswith('image/'):
                    raise ValueError('image unavailable')
                raw = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    raw.extend(chunk)
                    if len(raw) > 500000:
                        raise ValueError('image too large')
            return (info, bytes(raw))

    async def run_pending(self):
        if not self.enabled() or self.lock.locked():
            return 0
        async with self.lock:
            now = time.time()
            if self.db.execute('SELECT count(*) FROM public_visual_jobs WHERE attempt>?', (now - 86400,)).fetchone()[0] >= 6:
                return 0
            if self.db.execute('SELECT count(*) FROM public_visual_knowledge WHERE active=1').fetchone()[0] >= 100:
                return 0
            job = self.db.execute("SELECT * FROM public_visual_jobs WHERE state='queued' ORDER BY queued LIMIT 1").fetchone()
            if not job:
                return 0
            changed = self.db.execute("UPDATE public_visual_jobs SET state='learning',attempt=? WHERE url=? AND state='queued'", (now, job['url'])).rowcount
            self.db.commit()
            if changed != 1:
                return 0
            try:
                if not self.db.execute('SELECT 1 FROM moegirl_knowledge WHERE url=? AND active=1', (job['url'],)).fetchone():
                    raise ValueError('knowledge disabled')
                info, raw = await asyncio.wait_for(self.fetch(job['url'], job['title']), 22)
                if info['url'] != job['url'] or info['title'] != job['title'] or unsafe_memory(info['title'], json.dumps(info['appearance'], ensure_ascii=False)) or SECRET.search(json.dumps(info['appearance'], ensure_ascii=False)):
                    raise ValueError('source mismatch')
                ext = validate_image(raw)
                digest = hashlib.sha256(raw).hexdigest()
                filename = digest + ext
                path = self.root / filename
                temp = self.root / (filename + '.part')
                temp.write_bytes(raw)
                os.replace(temp, path)
                if not self.db.execute('SELECT 1 FROM moegirl_knowledge WHERE url=? AND active=1', (job['url'],)).fetchone():
                    raise ValueError('knowledge disabled')
                old = self.db.execute('SELECT active FROM public_visual_knowledge WHERE url=?', (job['url'],)).fetchone()
                if old and (not old['active']):
                    raise ValueError('disabled')
                self.db.execute('INSERT INTO public_visual_knowledge(url,title,title_key,appearance,image_source,file,sha256,checked) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(url) DO UPDATE SET title=excluded.title,title_key=excluded.title_key,appearance=excluded.appearance,image_source=excluded.image_source,file=excluded.file,sha256=excluded.sha256,checked=excluded.checked', (info['url'], info['title'], normalized(info['title']), json.dumps(info['appearance'], ensure_ascii=False), info['image_source'], filename, digest, time.time()))
                self.db.execute("UPDATE public_visual_jobs SET state='learned',error='' WHERE url=?", (job['url'],))
                self.db.commit()
                row = self.db.execute('SELECT * FROM public_visual_knowledge WHERE url=?', (job['url'],)).fetchone()
                assert row and self.valid_row(row)
                return 1
            except asyncio.CancelledError:
                self.db.execute("UPDATE public_visual_jobs SET state='queued' WHERE url=?", (job['url'],))
                self.db.commit()
                raise
            except Exception as exc:
                self.db.execute("UPDATE public_visual_jobs SET state='failed',error=? WHERE url=?", (type(exc).__name__, job['url']))
                self.db.commit()
                return 0

    def clean_request(self, request):
        old = set(getattr(request, '_agent_auto_visual_refs', []) or [])
        request.image_urls = [x for x in list(getattr(request, 'image_urls', None) or []) if x not in old]
        request._agent_auto_visual_refs = []
        request.contexts = [m for m in list(getattr(request, 'contexts', None) or []) if not (isinstance(m, dict) and str(m.get('content', '')).startswith(MARKER))]

    def inject(self, request, text):
        if not self.enabled():
            return
        old = set(getattr(request, '_agent_auto_visual_refs', []) or [])
        request.image_urls = [x for x in list(getattr(request, 'image_urls', None) or []) if x not in old]
        request._agent_auto_visual_refs = []
        remaining = max(0, 2 - len(getattr(request, '_agent_linked_visual_refs', []) or []))
        q = normalized(text)
        images = list(getattr(request, 'image_urls', None) or [])
        rows = []
        candidates = self.db.execute('SELECT * FROM public_visual_knowledge WHERE active=1 ORDER BY checked DESC').fetchall()
        candidates.sort(key=lambda r: (matches_title(r['title'], text), r['checked']), reverse=True)
        for r in candidates:
            if not images and (not matches_title(r['title'], text)):
                continue
            if not self.valid_row(r):
                continue
            fields = json.loads(r['appearance'])
            if not isinstance(fields, dict) or unsafe_memory(json.dumps(fields, ensure_ascii=False)):
                continue
            rows.append((r, fields))
            if len(rows) >= 3:
                break
        if not rows:
            return
        labels = []
        data = []
        for row, fields in rows:
            data.append({'title': row['title'], 'appearance': fields, 'source': row['url'], 'image_source': row['image_source']})
            if images and len(labels) < remaining and (len(images) + len(labels) < 16):
                path = str(self.root / row['file'])
                labels.append('第' + str(len(images) + len(labels) + 1) + '张=' + row['title'] + '的公开立绘参考')
                request._agent_auto_visual_refs.append(path)
        request.contexts = list(getattr(request, 'contexts', None) or []) + [{'role': 'user', 'content': MARKER + '\n' + POLICY + '\n' + json.dumps(data, ensure_ascii=False)}]
        if labels:
            request.image_urls = images + request._agent_auto_visual_refs
            request.system_prompt = (getattr(request, 'system_prompt', '') or '') + '\n新增自动学习参考边界：' + '；'.join(labels) + '。这些图仅作已标名的外观对照，不是待识别图片，不可因参考图而收藏或发送；未知候选不强行匹配。'
