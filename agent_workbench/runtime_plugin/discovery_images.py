"""Zero-to-two metadata-selected public images, authenticated local gallery."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio, hashlib, io, json, os, re, time, warnings
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
import aiohttp
from .public_page import public_url, PublicResolver
from .agent_shared.safety import SECRET, unsafe_memory
MAX_BYTES = 2 * 1024 * 1024

class ImageMetadata(HTMLParser):

    def __init__(self, base):
        super().__init__()
        self.base = base
        self.images = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        src = ''
        label = ''
        if tag == 'meta' and a.get('property', a.get('name', '')).lower() in {'og:image', 'twitter:image'}:
            src = a.get('content', '')
            label = '页面主图'
        elif tag == 'img':
            src = a.get('src') or a.get('data-src') or ''
            label = a.get('alt') or a.get('title') or ''
            if any((a.get(k, '').isdigit() and int(a[k]) < 120 for k in ['width', 'height'])):
                return
        if not src or len(self.images) >= 6 or SECRET.search(label) or unsafe_memory(label):
            return
        try:
            url = public_url(urljoin(self.base, src))
        except ValueError:
            return
        if re.search('avatar|favicon|logo|tracking|pixel|badge', url, re.I):
            return
        if any((r['url'] == url for r in self.images)):
            return
        self.images.append({'url': url, 'caption': label[:60]})

def candidates(html, url):
    parser = ImageMetadata(url)
    parser.feed(html)
    return parser.images[:4]

class DiscoveryImages:

    def __init__(self, db, root, clock=time.time):
        self.db, self.root, self.clock = (db, Path(root), clock)
        self.root.mkdir(parents=True, exist_ok=True)
        db.execute("CREATE TABLE IF NOT EXISTS exploration_images(id INTEGER PRIMARY KEY,run_id INTEGER,\n          image_url TEXT,page_url TEXT,caption TEXT,reason TEXT,file TEXT DEFAULT '',sha256 TEXT DEFAULT '',\n          size INTEGER DEFAULT 0,status TEXT,error TEXT DEFAULT '',active INTEGER DEFAULT 1,created REAL,\n          UNIQUE(run_id,image_url))")
        db.execute("UPDATE exploration_images SET status='interrupted',error='restart' WHERE status='pending'")
        db.commit()

    async def download(self, url):
        connector = aiohttp.TCPConnector(resolver=PublicResolver(), use_dns_cache=False)
        async with aiohttp.ClientSession(connector=connector, trust_env=False, cookie_jar=aiohttp.DummyCookieJar(), timeout=aiohttp.ClientTimeout(total=12, connect=4), auto_decompress=False, headers={'User-Agent': 'AgentPublicReader/1.0', 'Accept-Encoding': 'identity'}) as session:
            target = public_url(url)
            for _ in range(3):
                async with session.get(target, allow_redirects=False) as response:
                    if response.status in {301, 302, 303, 307, 308}:
                        target = public_url(urljoin(target, response.headers.get('Location', '')))
                        continue
                    if response.status != 200:
                        raise ValueError('image_http_status')
                    if response.headers.get('Content-Encoding', 'identity') not in {'', 'identity'}:
                        raise ValueError('encoded_image')
                    if response.headers.get('Content-Type', '').split(';')[0] not in {'image/png', 'image/jpeg', 'image/webp', 'image/gif'}:
                        raise ValueError('unsupported_image_type')
                    data = bytearray()
                    async for chunk in response.content.iter_chunked(16384):
                        data.extend(chunk)
                        if len(data) > MAX_BYTES:
                            raise ValueError('image_too_large')
                    return bytes(data)
            raise ValueError('too_many_redirects')

    @staticmethod
    def sanitize(data):
        from PIL import Image
        if len(data) > MAX_BYTES:
            raise ValueError('image_too_large')
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as im:
                if im.format not in {'PNG', 'JPEG', 'GIF', 'WEBP'} or min(im.size) < 120 or im.width * im.height > 16000000:
                    raise ValueError('unsupported_image')
                im.seek(0)
                im.thumbnail((1280, 1280))
                im = im.convert('RGB')
                out = io.BytesIO()
                im.save(out, 'PNG', optimize=True)
                result = out.getvalue()
                if len(result) > MAX_BYTES:
                    raise ValueError('image_too_large')
                return result

    async def collect(self, run, picks, images, fetch=None):
        if not isinstance(picks, list):
            return 0
        fetch = fetch or self.download
        accepted = 0
        for pick in picks[:2]:
            if not isinstance(pick, dict) or type(pick.get('id')) is not int:
                continue
            item = next((r for r in images if r['id'] == pick['id']), None)
            if not item:
                continue
            reason = str(pick.get('reason', ''))[:60]
            if not reason or SECRET.search(reason) or unsafe_memory(reason):
                continue
            try:
                url = public_url(item['url'])
                page = public_url(item['page_url'])
            except ValueError:
                continue
            if self.db.execute("SELECT 1 FROM exploration_images WHERE image_url=? AND status='saved' AND active=1", (url,)).fetchone():
                continue
            with self.db:
                if self.db.execute('SELECT count(*) FROM exploration_images WHERE run_id=?', (run,)).fetchone()[0] >= 2:
                    break
                cursor = self.db.execute("INSERT OR IGNORE INTO exploration_images\n                  (run_id,image_url,page_url,caption,reason,status,created) VALUES(?,?,?,?,?,'pending',?)", (run, url, page, str(item.get('caption', ''))[:60], reason, self.clock()))
            if not cursor.rowcount:
                continue
            ident = cursor.lastrowid
            try:
                used = sum((p.stat().st_size for p in self.root.glob('*.png')))
                if used >= 128 * 1024 * 1024:
                    raise ValueError('gallery_capacity')
                data = self.sanitize(await asyncio.wait_for(fetch(url), 15))
                sha = hashlib.sha256(data).hexdigest()
                name = sha + '.png'
                path = self.root / name
                if not path.exists():
                    if used + len(data) > 128 * 1024 * 1024:
                        raise ValueError('gallery_capacity')
                    temp = path.with_suffix('.new')
                    temp.write_bytes(data)
                    os.replace(temp, path)
                with self.db:
                    self.db.execute("UPDATE exploration_images SET file=?,sha256=?,size=?,status='saved' WHERE id=?", (name, sha, len(data), ident))
                accepted += 1
            except asyncio.CancelledError:
                with self.db:
                    self.db.execute("UPDATE exploration_images SET status='interrupted',error='cancelled' WHERE id=?", (ident,))
                raise
            except Exception as exc:
                code = str(exc) if type(exc) is ValueError else type(exc).__name__
                with self.db:
                    self.db.execute("UPDATE exploration_images SET status='failed',error=? WHERE id=?", (code[:60], ident))
        return accepted
