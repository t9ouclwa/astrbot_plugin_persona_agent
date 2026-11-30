"""Reversible aging, explicit revisits and independent usage bookkeeping."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from datetime import datetime
from zoneinfo import ZoneInfo
import math, re, time
DAYS = 30
HALF_LIFE_DAYS = 30
STRENGTH_FLOOR = 0.05
ZONE = calendar_zone()
IDENTITY_FIELDS = {'name', 'nickname', 'nicknames', 'alias', 'aliases', 'qq', 'qq_id', 'age', 'birthday', 'gender', 'hometown', 'city', 'school', 'school_city', 'major', 'year', 'grade', 'job', 'occupation', 'identity', '姓名', '称呼', '昵称', '年龄', '生日', '性别', '家乡', '学校', '专业', '年级', '职业'}
CORE_FIELDS = {'standing_agreement', 'personal_boundary', 'long_term_agreement', '长期约定', '个人边界'}
REVISIT = re.compile('还记得|记不记得|记得.{0,12}(?:上次|那次|之前)|上次|那次|之前.{0,12}(?:说过|提过)|以前.{0,12}(?:说过|提过)')
STOP_TERMS = {'之前', '上次', '那次', '以前', '记得', '还记', '不记', '记不', '得我', '我说', '说过', '提过', '什么', '这个', '那个', '东西', '事情', '时候', '今天', '昨天', '周末', '喜欢', '最近', '现在', '已经', '我的', '你的', '我是', '我们', '你们', '一起', '就是', '可以', '一下', '一下子'}

def protected_reason(row, important=False):
    if important:
        return '手动标为重要'
    if row.get('subject_type') != 'user':
        return '当前角色自身或群内记忆'
    if row.get('layer') == 'core' or row.get('field') in CORE_FIELDS:
        return '长期约定或个人边界'
    if row.get('kind') == 'profile' or row.get('field') in IDENTITY_FIELDS:
        return '身份资料'
    if row.get('kind') == 'preference':
        return '长期喜好'
    return ''

def _number(value, default=0):
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else default

def strength(row, meta=None, important=False, now=None):
    if not row.get('active', 1):
        return 0.0
    if protected_reason(row, important):
        return 1.0
    meta = meta or {}
    now = time.time() if now is None else now
    anchor = max(_number(meta.get('last_confirmed')), _number(meta.get('last_woken')), _number(row.get('updated')), _number(row.get('created')))
    elapsed = max(0.0, (now - anchor) / 86400 - DAYS)
    return max(STRENGTH_FLOOR, 2.0 ** (-elapsed / HALF_LIFE_DAYS))

def lifecycle_view(db, row, important=False, now=None):
    exists = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_lifecycle'").fetchone()
    record = db.execute('SELECT * FROM memory_lifecycle WHERE memory_id=?', (row['id'],)).fetchone() if exists else None
    meta = dict(record) if record else {}
    return {'retention_strength': round(strength(row, meta, important, now) * 100, 1), 'retention_state': meta.get('state', 'active' if row.get('active', 1) else 'inactive'), **{k: meta.get(k, 0) for k in ('last_retrieved', 'last_used', 'last_confirmed', 'last_woken')}}

class MemoryRetention:

    def __init__(self, db):
        self.db = db
        self.last_scan = 0
        db.executescript("CREATE TABLE IF NOT EXISTS memory_importance(memory_id INTEGER PRIMARY KEY,important INTEGER NOT NULL,updated REAL NOT NULL);\n        CREATE TABLE IF NOT EXISTS memory_fade_log(domain TEXT,subject_id TEXT,day TEXT,memory_id INTEGER,at REAL,PRIMARY KEY(domain,subject_id,day));\n        CREATE TABLE IF NOT EXISTS memory_lifecycle(memory_id INTEGER PRIMARY KEY,state TEXT NOT NULL,\n            last_retrieved REAL NOT NULL DEFAULT 0,last_used REAL NOT NULL DEFAULT 0,\n            last_confirmed REAL NOT NULL DEFAULT 0,last_woken REAL NOT NULL DEFAULT 0,\n            strength REAL NOT NULL DEFAULT 1,strength_at REAL NOT NULL DEFAULT 0);\n        CREATE TABLE IF NOT EXISTS memory_lifecycle_events(id INTEGER PRIMARY KEY,memory_id INTEGER NOT NULL,\n            kind TEXT NOT NULL,at REAL NOT NULL,source_ref TEXT NOT NULL DEFAULT '',UNIQUE(memory_id,kind,source_ref));\n        CREATE TABLE IF NOT EXISTS memory_decay_runs(day TEXT PRIMARY KEY,at REAL NOT NULL);\n        CREATE TABLE IF NOT EXISTS memory_lifecycle_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);\n        INSERT OR IGNORE INTO memory_lifecycle(memory_id,state,last_confirmed)\n            SELECT id,CASE WHEN active=1 THEN 'active' ELSE 'inactive' END,0 FROM memories;\n        ")
        if db.execute("INSERT OR IGNORE INTO memory_lifecycle_meta VALUES('confirmation_provenance','v1')").rowcount:
            db.execute("UPDATE memory_lifecycle SET last_confirmed=0 WHERE last_woken=0\n                AND last_confirmed=(SELECT updated FROM memories WHERE id=memory_id)\n                AND NOT EXISTS(SELECT 1 FROM memory_lifecycle_events e\n                    WHERE e.memory_id=memory_lifecycle.memory_id AND e.kind IN ('confirmed','manual_restored'))")
        db.commit()

    def important(self, ident):
        r = self.db.execute('SELECT important FROM memory_importance WHERE memory_id=?', (ident,)).fetchone()
        return bool(r and r[0])

    def _meta(self, ident):
        r = self.db.execute('SELECT * FROM memory_lifecycle WHERE memory_id=?', (ident,)).fetchone()
        return dict(r) if r else {}

    def _ensure(self, row):
        self.db.execute('INSERT OR IGNORE INTO memory_lifecycle(memory_id,state,last_confirmed) VALUES(?,?,?)', (row['id'], 'active' if row['active'] else 'inactive', 0))

    def _event(self, ident, kind, now, source):
        return bool(self.db.execute('INSERT OR IGNORE INTO memory_lifecycle_events(memory_id,kind,at,source_ref) VALUES(?,?,?,?)', (ident, kind, now, str(source))).rowcount)

    def candidates(self, now=None):
        now = time.time() if now is None else now
        day = datetime.fromtimestamp(now, calendar_zone()).date().isoformat()
        result = []
        seen = set()
        used = {(r[0], r[1]) for r in self.db.execute('SELECT domain,subject_id FROM memory_fade_log WHERE day=?', (day,))}
        rows = self.db.execute("SELECT m.*,COALESCE(p.important,0) AS important FROM memories m LEFT JOIN memory_importance p ON p.memory_id=m.id WHERE m.active=1 AND m.subject_type='user' ORDER BY m.updated,m.created,m.id").fetchall()
        eligible = []
        for record in rows:
            r = dict(record)
            meta = self._meta(r['id'])
            anchor = max(_number(r['updated']), _number(r['created']), _number(meta.get('last_confirmed')), _number(meta.get('last_woken')))
            if now - anchor < DAYS * 86400 or not math.isfinite(_number(r['updated'], float('inf'))):
                continue
            eligible.append((anchor, r))
        for _, r in sorted(eligible, key=lambda pair: (pair[0], pair[1]['created'], pair[1]['id'])):
            key = (r['domain'], r['subject_id'])
            if key in used or key in seen or protected_reason(r, r['important']):
                continue
            seen.add(key)
            result.append(r)
        return (day, result)

    def sweep(self, now=None):
        now = time.time() if now is None else now
        if now - self.last_scan < 60:
            return 0
        self.db.execute('BEGIN IMMEDIATE')
        try:
            day, rows = self.candidates(now)
            first = self.db.execute('INSERT OR IGNORE INTO memory_decay_runs VALUES(?,?)', (day, now)).rowcount
            if first:
                for record in self.db.execute('SELECT * FROM memories').fetchall():
                    r = dict(record)
                    self._ensure(r)
                    self.db.execute('UPDATE memory_lifecycle SET strength=?,strength_at=? WHERE memory_id=?', (strength(r, self._meta(r['id']), self.important(r['id']), now), now, r['id']))
            else:
                rows = []
            for r in rows:
                self._ensure(r)
                self.db.execute('INSERT INTO memory_fade_log VALUES(?,?,?,?,?)', (r['domain'], r['subject_id'], day, r['id'], now))
                self.db.execute('UPDATE memories SET active=0 WHERE id=? AND active=1', (r['id'],))
                self.db.execute("UPDATE memory_lifecycle SET state='faded',strength=0,strength_at=? WHERE memory_id=?", (now, r['id']))
                self._event(r['id'], 'faded', now, day)
            self.db.commit()
            self.last_scan = now
            return len(rows)
        except Exception:
            self.db.rollback()
            raise

    def retrieved(self, ids, now=None):
        now = time.time() if now is None else now
        for ident in ids:
            r = self.db.execute('SELECT * FROM memories WHERE id=? AND active=1', (ident,)).fetchone()
            if r:
                self._ensure(dict(r))
                self.db.execute('UPDATE memory_lifecycle SET last_retrieved=max(last_retrieved,?) WHERE memory_id=?', (now, ident))
        self.db.commit()

    def confirmed(self, ident, stamp, source='', now=None):
        now = time.time() if now is None else now
        stamp = min(now, _number(stamp, now))
        r = self.db.execute('SELECT * FROM memories WHERE id=?', (ident,)).fetchone()
        if not r:
            return
        self._ensure(dict(r))
        meta = self._meta(ident)
        if stamp <= meta.get('last_confirmed', 0):
            return
        self._event(ident, 'confirmed', now, source)
        self.db.execute("UPDATE memory_lifecycle SET state='active',last_confirmed=?,strength=1,strength_at=? WHERE memory_id=?", (stamp, now, ident))
        self.db.execute('UPDATE memories SET active=1 WHERE id=?', (ident,))

    def superseded(self, ids, now=None):
        now = time.time() if now is None else now
        for ident in ids:
            r = self.db.execute('SELECT * FROM memories WHERE id=?', (ident,)).fetchone()
            if r:
                self._ensure(dict(r))
                self.db.execute("UPDATE memory_lifecycle SET state='superseded',strength=0,strength_at=? WHERE memory_id=?", (now, ident))
                self._event(ident, 'superseded', now, str(now))

    def revisit(self, row, query, source_ref, now=None):
        now = time.time() if now is None else now
        if not source_ref or not REVISIT.search(query) or self._meta(row['id']).get('state') != 'faded':
            return False

        def terms(value):
            value = re.sub('\\s+', '', value.lower())
            zh = ''.join(re.findall('[\\u4e00-\\u9fff]', value))
            return (set(re.findall('[a-z0-9_]{3,}', value)) | {zh[i:i + 2] for i in range(max(0, len(zh) - 1))}) - STOP_TERMS
        overlap = terms(query) & terms(row['content'])
        if len(overlap) < 2 and (not any((len(t) >= 4 for t in overlap))):
            return False
        conflict = self.db.execute('SELECT 1 FROM memories WHERE id!=? AND domain=? AND subject_type=?\n            AND subject_id=? AND field=? AND active=1 AND (visibility=? OR source_session=?) LIMIT 1', (row['id'], row['domain'], row['subject_type'], row['subject_id'], row['field'], row['visibility'], row['source_session'])).fetchone()
        if conflict:
            return False
        if not self._event(row['id'], 'woken', now, source_ref):
            return False
        self.db.execute('UPDATE memories SET active=1 WHERE id=? AND active=0', (row['id'],))
        self.db.execute("UPDATE memory_lifecycle SET state='active',last_woken=?,strength=1,strength_at=? WHERE memory_id=?", (now, now, row['id']))
        return True

    def used(self, ids, text, now=None):
        now = time.time() if now is None else now
        normal = re.sub('\\s+', '', text)
        for ident in ids:
            r = self.db.execute('SELECT * FROM memories WHERE id=? AND active=1', (ident,)).fetchone()
            if not r:
                continue
            content = re.sub('\\s+', '', r['content'])
            if len(content) >= 4 and any((content[i:i + 4] in normal for i in range(len(content) - 3))):
                self._ensure(dict(r))
                self.db.execute('UPDATE memory_lifecycle SET last_used=max(last_used,?) WHERE memory_id=?', (now, ident))
        self.db.commit()
from .safety import unsafe_memory, validate_memory_content
PROFILE_FIELDS = {'school_name', 'school_city', 'school_type', 'major', 'year', 'courses', 'age', 'hometown'}

def visible_memory(m, session, sender, group_id):
    if m['visibility'] == 'private':
        return not group_id and m['source_session'] == session and (m['source_sender'] == str(sender))
    if m['visibility'] == 'character':
        return m['subject_type'] == 'bot'
    return bool(group_id) and (m['subject_type'] == 'user' and m['subject_id'] == str(sender) or (m['subject_type'] == 'group' and m['subject_id'] == str(group_id))) or (not group_id and m['subject_type'] == 'user' and (m['subject_id'] == str(sender)))

def profile_values(db, domain, owner, fields):
    fields = PROFILE_FIELDS.intersection(fields)
    data = {r['field']: r['content'] for r in db.execute('SELECT field,content FROM character_profile WHERE domain=?', (domain,)) if r['field'] in fields and (not unsafe_memory(r['field'], r['content']))}
    if owner:
        for r in db.execute("SELECT field,content FROM memories WHERE domain=? AND subject_type='bot' AND visibility='character' AND active=1 AND source_sender=? ORDER BY updated", (domain, str(owner))):
            if r['field'] in fields and (not unsafe_memory(r['content'])):
                data[r['field']] = r['content']
    return data

def _manual_lifecycle(db, ident, active, stamp):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_lifecycle'").fetchone():
        return
    state = 'active' if active else 'deleted'
    db.execute('INSERT OR IGNORE INTO memory_lifecycle(memory_id,state,last_confirmed) VALUES(?,?,?)', (ident, state, stamp))
    db.execute('UPDATE memory_lifecycle SET state=?,last_confirmed=CASE WHEN ? THEN ? ELSE last_confirmed END,strength=?,strength_at=? WHERE memory_id=?', (state, int(active), stamp, int(active), stamp, ident))
    db.execute('INSERT INTO memory_lifecycle_events(memory_id,kind,at,source_ref) VALUES(?,?,?,?)', (ident, 'manual_restored' if active else 'manual_deleted', stamp, str(stamp)))

def set_memory_active(db, ident, active):
    db.execute('UPDATE memories SET active=? WHERE id=?', (int(active), ident))
    _manual_lifecycle(db, ident, active, time.time())

def write_memory_edit(db, table, row, content, active, stamp):
    if table not in {'memories', 'taught_public_knowledge', 'character_journal'}:
        raise ValueError('不支持的记忆类型')
    field = row.get('field', row.get('topic', ''))
    if active and (not validate_memory_content(field, content)):
        raise ValueError('记忆不能保存权限、泄露或操作规则；可以先停用此条')
    if table == 'character_journal':
        db.execute('UPDATE character_journal SET text=?,active=?,superseded_reason=? WHERE id=?', (content, int(active), 'owner_console_edit', row['id']))
    else:
        db.execute('UPDATE ' + table + ' SET content=?,active=?,updated=? WHERE id=?', (content, int(active), stamp, row['id']))
        if table == 'memories':
            _manual_lifecycle(db, row['id'], active, stamp)
