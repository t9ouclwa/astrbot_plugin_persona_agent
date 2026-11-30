from .usage_meter import tagged
"""Source-verified extraction batches with a persistent, independent budget."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio
from datetime import datetime
import json
import sqlite3
import time
import uuid
from zoneinfo import ZoneInfo
from .memory import words, parse_items
from .topic_recency import incidental_tarot
ZONE = calendar_zone()
MAX_ROWS = 24
INPUT_CAP = 4600
OUTPUT_CAP = 640
DAILY_CALLS = 6
DAILY_TOKENS = 24000
COOLDOWN = 600

def authorized_batch(session, rows, config):
    if not rows:
        return False
    parts = str(session).split(':', 2)
    if len(parts) != 3 or parts[1] not in {'FriendMessage', 'GroupMessage'}:
        return False
    kind, target = parts[1:]
    domains = {str(r['domain']) for r in rows}
    if len(domains) != 1:
        return False
    bot_id = next(iter(domains)).split(':', 1)[-1]
    allowed = {str(x) for x in config.get('private_user_ids' if kind == 'FriendMessage' else 'group_ids', [])}
    if not config.get('enabled', True) or target not in allowed:
        return False
    for r in rows:
        if r['session'] != session or r['role'] not in {'user', 'assistant'}:
            return False
        if kind == 'FriendMessage':
            if r['group_id'] or (r['role'] == 'user' and str(r['sender']) != target):
                return False
        elif str(r['group_id']) != target:
            return False
        if r['role'] == 'assistant' and str(r['sender']) != bot_id:
            return False
    return True

class BatchBudget:

    def __init__(self, db, clock=time.time):
        self.db = db
        self.clock = clock
        db.executescript("CREATE TABLE IF NOT EXISTS memory_batch_jobs(\n          id TEXT PRIMARY KEY,at REAL,day TEXT,session TEXT,kind TEXT,source_ids TEXT,\n          reserved INTEGER,spent INTEGER,state TEXT,error TEXT DEFAULT '');\n          CREATE TABLE IF NOT EXISTS memory_batch_control(key TEXT PRIMARY KEY,value TEXT);\n          INSERT OR IGNORE INTO memory_batch_control VALUES('verification_hold','1');\n          INSERT OR IGNORE INTO memory_batch_control VALUES('not_before','0');")
        db.commit()

    def get(self, key):
        r = self.db.execute('SELECT value FROM memory_batch_control WHERE key=?', (key,)).fetchone()
        return r[0] if r else ''

    def release(self, delay=600):
        with self.db:
            self.db.execute("UPDATE memory_batch_control SET value='0' WHERE key='verification_hold'")
            self.db.execute("UPDATE memory_batch_control SET value=? WHERE key='not_before'", (str(self.clock() + delay),))

    def status(self):
        now = self.clock()
        day = datetime.fromtimestamp(now, calendar_zone()).date().isoformat()
        n, total = self.db.execute('SELECT count(*),COALESCE(sum(COALESCE(spent,reserved)),0) FROM memory_batch_jobs WHERE day=?', (day,)).fetchone()
        last = self.db.execute('SELECT max(at) FROM memory_batch_jobs').fetchone()[0] or 0
        return {'hold': self.get('verification_hold') != '0', 'calls_today': n, 'tokens_today': total, 'daily_call_cap': DAILY_CALLS, 'daily_token_cap': DAILY_TOKENS, 'next_after': max(float(self.get('not_before') or 0), last + COOLDOWN)}

    def reason(self, cost=0):
        s = self.status()
        if s['hold']:
            return 'verification_hold'
        if self.clock() < s['next_after']:
            return 'global_cooldown'
        if s['calls_today'] >= DAILY_CALLS:
            return 'daily_batch_limit'
        if s['tokens_today'] + cost > DAILY_TOKENS:
            return 'daily_token_limit'
        return ''

    def reserve(self, session, kind, rows, cost):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            reason = self.reason(cost)
            if reason:
                self.db.rollback()
                return (None, reason)
            ident = uuid.uuid4().hex
            now = self.clock()
            day = datetime.fromtimestamp(now, calendar_zone()).date().isoformat()
            self.db.execute('INSERT INTO memory_batch_jobs(id,at,day,session,kind,source_ids,reserved,state) VALUES(?,?,?,?,?,?,?,?)', (ident, now, day, session, kind, json.dumps([r['id'] for r in rows]), cost, 'reserved'))
            self.db.commit()
            return (ident, '')
        except Exception:
            self.db.rollback()
            raise

    def finish(self, ident, response=None, error=''):
        total = getattr(getattr(response, 'usage', None), 'total_tokens', None)
        with self.db:
            self.db.execute('UPDATE memory_batch_jobs SET state=?,spent=?,error=? WHERE id=?', ('failed' if error else 'complete', total if isinstance(total, int) and total > 0 else None, error, ident))

class MemoryQueue:

    def __init__(self, plugin, clock=time.time):
        self.p = plugin
        self.clock = clock
        self.db = plugin.brain.db
        self.budget = BatchBudget(self.db, clock)
        self.deferred = ''

    def ordered_sessions(self):
        sessions = self.p.brain.sessions()

        def key(session):
            last = self.db.execute('SELECT max(at) FROM memory_batch_jobs WHERE session=?', (session,)).fetchone()[0] or 0
            recent = self.db.execute('SELECT max(created) FROM messages WHERE session=? AND processed=0', (session,)).fetchone()[0] or 0
            return (last, -recent)
        return sorted(sessions, key=key)

    def rows(self, session):
        last = self.db.execute('SELECT kind FROM memory_batch_jobs WHERE session=? ORDER BY at DESC LIMIT 1', (session,)).fetchone()
        recent = []
        if not last or last[0] != 'recent':
            recent = self.db.execute('SELECT * FROM messages WHERE session=? AND processed=0 AND created>=? ORDER BY id DESC LIMIT ?', (session, self.clock() - 86400, MAX_ROWS)).fetchall()
        if recent:
            return ([dict(r) for r in reversed(recent)], 'recent')
        return (self.p.brain.pending(session, MAX_ROWS), 'backfill')

    def payload(self, rows, system, count):
        compact = [{k: r[k] for k in ('id', 'role', 'sender', 'group_id', 'created', 'text')} for r in rows]
        terms = words(' '.join((r['text'] for r in rows if r['role'] == 'user')))
        known = [dict(r) for r in self.db.execute('SELECT subject_type,subject_id,field,content FROM memories WHERE domain=? AND active=1 AND (source_session=? OR visibility="character") LIMIT 100', (rows[0]['domain'], rows[0]['session']))]
        known.sort(key=lambda m: len(terms & words(m['content'])), reverse=True)
        data = {'owner_id': self.p.brain.owner, 'known_memories': known[:4], 'messages': compact}
        while True:
            text = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
            if count(system) + count(text) <= INPUT_CAP:
                return (rows[:len(data['messages'])], text)
            if data['known_memories']:
                data['known_memories'].pop()
                continue
            if len(data['messages']) > 1:
                data['messages'].pop()
                continue
            return ([], '')

    async def extract(self, session, system):
        p = self.p
        async with p.lock:
            self.deferred = self.budget.reason()
            if self.deferred:
                return 0
            rows, kind = self.rows(session)
            if not authorized_batch(session, rows, p.config):
                self.deferred = 'source_not_authorized'
                return 0
            if not any((r['role'] == 'user' for r in rows)):
                p.brain.save_items(rows, [])
                self.deferred = ''
                return 0
            failures = self.db.execute('SELECT at,state FROM memory_batch_jobs WHERE session=? ORDER BY at DESC LIMIT 3', (session,)).fetchall()
            n = next((i for i, r in enumerate(failures) if r['state'] != 'failed'), len(failures))
            if n and self.clock() - failures[0]['at'] < min(21600, COOLDOWN * 2 ** n):
                self.deferred = 'failure_backoff'
                return 0
            chosen, prompt = self.payload(rows, system, p.request_budget.count)
            if not chosen:
                self.deferred = 'oversize_source_retained'
                return 0
            reserved = p.request_budget.count(system) + p.request_budget.count(prompt) + OUTPUT_CAP + 256
            ident, self.deferred = self.budget.reserve(session, kind, chosen, reserved)
            if not ident:
                return 0
            response = None
            p.brain.attempt(session)
            try:
                provider_id = str(p.config.get('provider_id', ''))
                if not provider_id:
                    provider_id = await p.context.get_current_chat_provider_id(session)
                provider = p.context.get_provider_by_id(provider_id)
                if not provider or not getattr(provider, 'client', None):
                    raise RuntimeError('unsupported_memory_provider')
                response = await tagged('memory', provider.client.with_options(max_retries=0, timeout=40).chat.completions.create, model=provider.get_model(), messages=[{'role': 'system', 'content': system}, {'role': 'user', 'content': prompt}], max_tokens=OUTPUT_CAP, stream=False, extra_body={'thinking': {'type': 'disabled'}})
                choice = response.choices[0]
                if choice.finish_reason != 'stop':
                    raise ValueError('incomplete_memory_json')
                items = parse_items(choice.message.content or '')
                items = [i for i in items if isinstance(i, dict) and (not (i.get('kind') in {'inside_joke', 'mannerism'} and p.trends.excluded(str(i.get('content', ''))))) and (not incidental_tarot(i))]
                saved = 0
                if getattr(p, 'growth', None):
                    saved += p.growth.from_batch(chosen, items)
                saved += p.brain.save_items(chosen, items, share_private_low_risk=p.config.get('share_private_low_risk', False))
                self.budget.finish(ident, response)
                p.last_error = ''
                return saved
            except BaseException as exc:
                self.budget.finish(ident, response, type(exc).__name__)
                if isinstance(exc, asyncio.CancelledError):
                    raise
                p.last_error = type(exc).__name__
                p.brain.attempt(session, p.last_error)
                return 0
            finally:
                if getattr(p, 'usage_ledger', None):
                    p.usage_ledger.record('memory', provider.get_model() if 'provider' in locals() and provider else 'unknown', response)
