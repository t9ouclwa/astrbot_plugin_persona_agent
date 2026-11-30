"""Local, source-scoped durable conversational memory; no network dependencies."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import sqlite3
import time
from pathlib import Path
try:
    from .agent_shared.development import blocked_entities
except ImportError:
    from agent_shared.development import blocked_entities
try:
    from .injection_guard import unsafe_memory, authority_field
except ImportError:
    from injection_guard import unsafe_memory, authority_field
try:
    from .agent_shared.safety import SECRET, validate_memory_content
    from .agent_shared.memory import visible_memory, set_memory_active, strength, PROFILE_FIELDS
except ImportError:
    from agent_shared.safety import SECRET, validate_memory_content
    from agent_shared.memory import visible_memory, set_memory_active, strength, PROFILE_FIELDS
KINDS = {'profile', 'preference', 'plan', 'event', 'inside_joke', 'mannerism'}
DYNAMIC_BOT_FIELDS = {'games', 'hobbies', 'likes', 'dislikes'}
BOT_FIELDS = PROFILE_FIELDS | DYNAMIC_BOT_FIELDS | {'speech_style'}
SETTING = re.compile('(你|当前角色).{0,20}(学校|大学|学院|城市|家乡|老家|家在|游戏|rating|年龄|几岁|专业|学的是|读的是|学什么|学.{1,12}(?:专业|吧|$)|课程|大一|大二|大三|大四|喜欢|爱好|玩的是|玩什么|最近玩|设定|记住|口癖)|(?:学校|专业|课程|爱好|游戏).{0,15}(设为|改成|改为|是)', re.S)
PRIVATE_SHARING_BLOCK = re.compile('保密|秘密|别.{0,5}(?:说|提|告诉)|不要.{0,5}(?:说|提|告诉)|不公开|仅.{0,4}私聊|只.{0,4}私聊|不想让.{0,8}知道|感情|恋爱|前任|对象|暗恋|家人|父母|爸爸|妈妈|家庭|病|药|医院|身体|心理|抑郁|焦虑|工资|收入|余额|借钱|欠|花了|住|地址|定位|车站|航班|酒店|上班|下班|密码|密钥|配置|后台|权限|主人|owner|真实姓名|电话|手机号', re.I)
PRIVACY_REQUEST = re.compile('保密|秘密|别.{0,5}(?:说|提|告诉)|不要.{0,5}(?:说|提|告诉)|不公开|仅.{0,4}私聊|只.{0,4}私聊|不想让.{0,8}知道')
SHAREABLE_PREFERENCES = {'games': '游戏|玩|打', 'music': '音乐|歌|听', 'books': '书|阅读|小说|读', 'movies': '电影|影视|看|剧', 'anime': '动漫|动画|番', 'food': '吃|喝|口味|食物|饮料'}

def shareable_private_preference(source, item):
    """Model nomination plus a narrow low-risk topic allowlist, never raw history."""
    topic = SHAREABLE_PREFERENCES.get(str(item.get('field', '')))
    text = str(source['text']) + ' ' + str(item.get('content', ''))
    return item.get('share_to_groups') is True and item.get('kind') == 'preference' and bool(topic) and bool(re.search(topic, text)) and (not re.search('推荐|安利|一起|陪|同学|室友|朋友|群友|其他群|另一个群', text)) and (not PRIVATE_SHARING_BLOCK.search(text)) and (not SECRET.search(text))

def words(text):
    text = re.sub('\\s+', '', text.lower())
    result = set(re.findall('[a-z0-9_]{2,}', text))
    chinese = ''.join(re.findall('[\\u4e00-\\u9fff]', text))
    result.update((chinese[i:i + 2] for i in range(max(0, len(chinese) - 1))))
    return result

def parse_items(raw):
    raw = raw.strip()
    if raw.startswith('```'):
        raw = re.sub('^```(?:json)?\\s*|\\s*```$', '', raw)
    value = json.loads(raw)
    if isinstance(value, dict):
        value = value.get('memories', [])
    if not isinstance(value, list):
        raise ValueError('memory extraction must return a list')
    return value[:12]
try:
    from .memory_retention import MemoryRetention
except ImportError:
    from memory_retention import MemoryRetention

class Brain:

    def __init__(self, path, owner):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.owner = str(owner)
        self.db = sqlite3.connect(str(path))
        self.db.row_factory = sqlite3.Row
        self.db.executescript('\n        PRAGMA journal_mode=WAL;\n        CREATE TABLE IF NOT EXISTS messages (\n          id INTEGER PRIMARY KEY, domain TEXT, session TEXT, message_id TEXT,\n          sender TEXT, name TEXT, role TEXT, text TEXT, group_id TEXT,\n          created REAL, processed INTEGER DEFAULT 0,\n          UNIQUE(domain,session,message_id,role));\n        CREATE TABLE IF NOT EXISTS memories (\n          id INTEGER PRIMARY KEY, domain TEXT, subject_type TEXT, subject_id TEXT,\n          field TEXT, kind TEXT, content TEXT, visibility TEXT, source_session TEXT,\n          source_group TEXT, source_sender TEXT, source_message INTEGER,\n          confidence REAL, created REAL, updated REAL, active INTEGER DEFAULT 1,\n          hits INTEGER DEFAULT 0);\n        CREATE INDEX IF NOT EXISTS memory_lookup ON memories(domain,active,subject_type,subject_id);\n        CREATE TABLE IF NOT EXISTS runs(session TEXT PRIMARY KEY, attempted REAL, error TEXT);\n        ')
        self.db.commit()
        self.retention = MemoryRetention(self.db)

    def record(self, domain, session, message_id, sender, name, role, text, group_id='', now=None):
        text = str(text).strip()
        if not text or len(text) > 65536 or SECRET.search(text):
            return False
        cur = self.db.execute('INSERT OR IGNORE INTO messages(domain,session,message_id,sender,name,role,text,group_id,created) VALUES(?,?,?,?,?,?,?,?,?)', (domain, session, str(message_id), str(sender), str(name)[:80], role, text, str(group_id or ''), now or time.time()))
        if role == 'user' and (not group_id) and PRIVACY_REQUEST.search(text):
            self.db.execute('UPDATE memories SET visibility="private" WHERE domain=? AND source_session=? AND source_sender=? AND subject_type="user" AND visibility="shared"', (domain, session, str(sender)))
        self.db.commit()
        return bool(cur.rowcount)

    def pending(self, session, limit=40):
        return [dict(r) for r in self.db.execute('SELECT * FROM messages WHERE session=? AND processed=0 ORDER BY id LIMIT ?', (session, limit))]

    def sessions(self):
        return [r[0] for r in self.db.execute('SELECT DISTINCT session FROM messages WHERE processed=0')]

    def due(self, session, interval=300, count=8, idle=120, now=None):
        now = now or time.time()
        rows = self.pending(session)
        if not rows:
            return False
        last = self.db.execute('SELECT attempted FROM runs WHERE session=?', (session,)).fetchone()
        urgent = any((r['role'] == 'user' and r['sender'] == self.owner and (not r['group_id']) and SETTING.search(r['text']) for r in rows))
        if last and now - last[0] < (30 if urgent else interval):
            return False
        return urgent or len(rows) >= count or now - rows[-1]['created'] >= idle

    def attempt(self, session, error=''):
        self.db.execute('INSERT INTO runs VALUES(?,?,?) ON CONFLICT(session) DO UPDATE SET attempted=excluded.attempted,error=excluded.error', (session, time.time(), error))
        self.db.commit()

    def save_items(self, rows, items, share_private_low_risk=False):
        """Derive source and visibility from actual messages, never model authority."""
        sources = {r['id']: r for r in rows}
        saved = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            source_id = item.get('source_id')
            if not isinstance(source_id, int):
                continue
            source = sources.get(source_id)
            if not source or source['role'] != 'user':
                continue
            typ = item.get('subject_type')
            kind = item.get('kind')
            content = str(item.get('content', '')).strip()
            field = str(item.get('field', '')).strip()[:60]
            if typ not in {'bot', 'user', 'group'} or kind not in KINDS or (not field) or (not 4 <= len(content) <= 240) or SECRET.search(content):
                continue
            if not validate_memory_content(field, content, source['text']):
                continue
            visibility = 'public' if source['group_id'] else 'private'
            subject = str(item.get('subject_id', ''))
            if typ == 'bot':
                if source['sender'] != self.owner or source['group_id'] or field not in BOT_FIELDS or (not SETTING.search(source['text'])):
                    continue
                subject = 'self'
                if field in DYNAMIC_BOT_FIELDS:
                    kind = 'preference' if field in {'games', 'hobbies', 'likes', 'dislikes'} else 'event'
                if item.get('share_as_character') is True and (not re.search('保密|秘密|别告诉|不要告诉|只在私聊|不公开', source['text'])):
                    visibility = 'character'
            elif typ == 'user':
                if subject != source['sender']:
                    continue
                if not source['group_id'] and share_private_low_risk and shareable_private_preference(source, item):
                    later = self.db.execute('SELECT text FROM messages WHERE domain=? AND session=? AND sender=? AND role="user" AND id>?', (source['domain'], source['session'], source['sender'], source['id'])).fetchall()
                    if not any((PRIVACY_REQUEST.search(r['text']) for r in later)):
                        visibility = 'shared'
                if re.search('当前角色|当前角色|你(?:读|学|玩|喜欢|大[一二三四]|最近|现在)', source['text']) and (not re.search('(?:我|本人|咱)(?:读|学|玩|喜欢|最近|现在|大[一二三四]|也)', source['text'])):
                    continue
                if field in {'year', 'major', 'age', 'school_name', 'school_city', 'school_type'}:
                    if field == 'year' and any((g in content and g not in source['text'] for g in ['大一', '大二', '大三', '大四'])):
                        continue
            else:
                if not source['group_id']:
                    continue
                subject = source['group_id']
            try:
                confidence = min(1.0, max(0.0, float(item.get('confidence', 0.7))))
            except (ValueError, TypeError):
                continue
            if confidence < 0.7:
                continue
            scope = source['session'] if visibility == 'private' and typ != 'bot' or typ == 'group' else ''
            old = self.db.execute('SELECT id,content,visibility,updated FROM memories WHERE domain=? AND subject_type=? AND subject_id=? AND field=? AND (visibility=? OR subject_type="bot" OR (subject_type="user" AND source_session=? AND source_group="")) AND (active=1 OR id IN (SELECT memory_id FROM memory_lifecycle WHERE state="faded")) AND (?="" OR source_session=?)', (source['domain'], typ, subject, field, visibility, source['session'], scope, scope)).fetchall()
            now = time.time()
            evidence_at = min(now, float(source.get('created') or now))
            equal = next((r for r in old if r['content'] == content and r['visibility'] == visibility), None)
            if equal:
                self.db.execute('UPDATE memories SET confidence=max(confidence,?) WHERE id=?', (confidence, equal['id']))
                self.retention.confirmed(equal['id'], source.get('created', now), str(source['id']), now)
                continue
            if any((r['updated'] > evidence_at for r in old)):
                continue
            preserve_pin = any((self.retention.important(r['id']) for r in old))
            for row in old:
                self.db.execute('UPDATE memories SET active=0 WHERE id=?', (row['id'],))
            self.retention.superseded([row['id'] for row in old], now)
            inserted = self.db.execute('INSERT INTO memories(domain,subject_type,subject_id,field,kind,content,visibility,source_session,source_group,source_sender,source_message,confidence,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (source['domain'], typ, subject, field, kind, content, visibility, source['session'], source['group_id'], source['sender'], source['id'], confidence, evidence_at, evidence_at))
            self.db.execute('INSERT OR IGNORE INTO memory_lifecycle(memory_id,state,last_confirmed) VALUES(?,?,?)', (inserted.lastrowid, 'active', min(now, source.get('created', now))))
            if preserve_pin:
                self.db.execute('INSERT OR REPLACE INTO memory_importance VALUES(?,1,?)', (inserted.lastrowid, now))
            saved += 1
        if rows:
            self.db.executemany('UPDATE messages SET processed=1 WHERE id=?', [(r['id'],) for r in rows])
        self.db.commit()
        return saved

    def recall(self, domain, session, sender, group_id, query, limit=8, *, accept=None, revisit_id='', now=None, retrieval_query=None):
        now = time.time() if now is None else now
        blocked = blocked_entities(self.db, domain)
        rows = self.db.execute("SELECT m.* FROM memories m LEFT JOIN memory_lifecycle l ON l.memory_id=m.id WHERE m.domain=? AND (m.active=1 OR l.state='faded') ORDER BY m.updated DESC LIMIT 2000", (domain,)).fetchall()
        candidates = []
        terms = words(retrieval_query or query)
        woken = 0
        source = self.db.execute("SELECT text,created FROM messages WHERE domain=? AND session=? AND message_id=? AND sender=? AND role='user'", (domain, session, str(revisit_id), str(sender))).fetchone() if revisit_id else None
        fresh = bool(source and source['text'] == query.strip()[:1500] and (0 <= now - source['created'] <= 300))
        with self.db:
            for row in rows:
                m = dict(row)
                if ('memories', str(m['id'])) in blocked:
                    continue
                if authority_field(m['field']) or unsafe_memory(m['field'], m['content']):
                    continue
                if not visible_memory(m, session, sender, group_id) or (accept and (not accept(m))):
                    continue
                if not m['active']:
                    if not fresh or woken >= 2 or (not self.retention.revisit(m, query, domain + '|' + session + '|' + str(revisit_id), now)):
                        continue
                    m['active'] = 1
                    woken += 1
                overlap = len(terms & words(m['content'] + ' ' + m['field'] if retrieval_query else m['content']))
                if retrieval_query and (not overlap):
                    continue
                weight = strength(m, self.retention._meta(m['id']), self.retention.important(m['id']), now)
                score = (overlap * 3 + (2 if m['subject_type'] == 'bot' else 1) + m['confidence']) * weight
                candidates.append((score, m))
        candidates.sort(key=lambda v: (v[0], v[1]['updated']), reverse=True)
        picked = [m for _, m in candidates[:limit]]
        self.db.executemany('UPDATE memories SET hits=hits+1 WHERE id=?', [(m['id'],) for m in picked])
        self.retention.retrieved([m['id'] for m in picked], now)
        return picked

    def forget(self, memory_id):
        set_memory_active(self.db, int(memory_id), False)
        self.db.commit()

    def stats(self):
        return {'active': self.db.execute('SELECT count(*) FROM memories WHERE active=1').fetchone()[0], 'pending': self.db.execute('SELECT count(*) FROM messages WHERE processed=0').fetchone()[0], 'failures': self.db.execute('SELECT count(*) FROM runs WHERE error!=""').fetchone()[0]}

    def prune(self, days=7):
        self.db.execute('DELETE FROM messages WHERE processed=1 AND created<?', (time.time() - days * 86400,))
        self.db.commit()
