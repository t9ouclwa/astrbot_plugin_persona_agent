"""Separate drafts/plans from receipt-confirmed wire content.

Existing messages and memories are not rewritten. New assistant history is
appended only after a native QQ message ID; hooks returning normally prove
neither delivery nor completion of all bubbles.
"""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from contextvars import ContextVar
import re
import time
import uuid
import logging
from .outbound_coordinator import OutboundSkipped
try:
    from .memory import SECRET
    from .protocol_guard import has_internal_protocol
    from .error_guard import has_internal_error
except ImportError:
    from memory import SECRET
    from protocol_guard import has_internal_protocol
    from error_guard import has_internal_error
CURRENT_REPLY = ContextVar('agent_confirmed_reply_source', default=None)

class DuplicateReply(OutboundSkipped):
    agent_duplicate_batch = True

def plain(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ''
    return ''.join((str((c.get('data') or {}).get('text', '')) for c in value if isinstance(c, dict) and c.get('type') == 'text'))

def safe(text):
    return '' if SECRET.search(text) or has_internal_protocol(text) or has_internal_error(text) else text

def compact(text):
    return re.sub('\\s+', '', text)

class ReplyDelivery:

    def __init__(self, brain, config, character=None):
        self.brain = brain
        self.db = brain.db
        self.config = config
        self.character = character
        self.db.executescript("\n        CREATE TABLE IF NOT EXISTS reply_attempts(\n          id TEXT PRIMARY KEY,domain TEXT,session TEXT,source_id TEXT,query TEXT,\n          draft TEXT DEFAULT '',generated TEXT DEFAULT '',prepared TEXT DEFAULT '',\n          state TEXT DEFAULT 'draft',created REAL,updated REAL);\n        CREATE INDEX IF NOT EXISTS reply_attempt_source ON reply_attempts(session,source_id);\n        CREATE TABLE IF NOT EXISTS reply_send_units(\n          id TEXT PRIMARY KEY,attempt_id TEXT,domain TEXT,session TEXT,source_id TEXT,\n          text TEXT,state TEXT,receipt TEXT DEFAULT '',created REAL,updated REAL);\n        CREATE TABLE IF NOT EXISTS reply_deliveries(\n          domain TEXT,session TEXT,receipt TEXT,attempt_id TEXT,source_id TEXT,text TEXT,at REAL,\n          PRIMARY KEY(domain,session,receipt));\n        CREATE INDEX IF NOT EXISTS reply_unit_attempt ON reply_send_units(attempt_id);\n        CREATE INDEX IF NOT EXISTS reply_delivery_attempt ON reply_deliveries(attempt_id,at);\n        CREATE INDEX IF NOT EXISTS reply_attempt_recent ON reply_attempts(domain,session,created);\n        ")
        self.db.execute("UPDATE reply_send_units SET state='unknown' WHERE state='submitted'")
        self.db.commit()
        self.restore_confirmed_history()

    def restore_confirmed_history(self):
        rows = self.db.execute("SELECT d.* FROM reply_deliveries d WHERE d.text<>'' AND d.at>=? AND NOT EXISTS(SELECT 1 FROM messages m WHERE m.domain=d.domain AND m.session=d.session AND m.role='assistant' AND m.message_id IN (d.receipt,'sent:'||d.receipt)) ORDER BY d.at LIMIT 1000", (time.time() - 7 * 86400,)).fetchall()
        for row in rows:
            group = row['session'].rsplit(':', 1)[-1] if ':GroupMessage:' in row['session'] else ''
            self.brain.record(row['domain'], row['session'], 'sent:' + row['receipt'], row['domain'].split(':', 1)[-1], '当前角色', 'assistant', row['text'], group, now=row['at'])

    def key(self, event):
        return ('qq:' + str(event.get_self_id()), str(event.unified_msg_origin), str(getattr(event.message_obj, 'message_id', '')))

    def attempt(self, event):
        key = self.key(event)
        item = getattr(event, '_agent_delivery_attempt', None)
        job = getattr(event, '_agent_outbound_intent', None)
        job_key = getattr(job, 'ident', '') if getattr(job, 'kind', '') in {'proactive', 'care'} else ''
        if not isinstance(item, dict) or item.get('key') != key or (job_key and item.get('initiative_job') != job_key):
            if job_key:
                for name in ('_agent_affect_choice', '_agent_followup'):
                    if hasattr(event, name):
                        delattr(event, name)
            ident = uuid.uuid4().hex
            stamp = time.time()
            coordinator = getattr(self, 'outbound', None)
            active = coordinator.current.get() if coordinator else None
            item = {'id': ident, 'key': key, 'event': event, 'initiative_job': job_key, 'kind': getattr(active, 'kind', '') or getattr(job, 'kind', '') or 'normal'}
            self.db.execute('INSERT INTO reply_attempts(id,domain,session,source_id,query,created,updated) VALUES(?,?,?,?,?,?,?)', (ident, *key, safe(str(event.message_str or '')), stamp, stamp))
            self.db.commit()
            event._agent_delivery_attempt = item
        return item

    def track(self, event):
        if getattr(getattr(event, '_agent_outbound_intent', None), 'kind', '') in {'proactive', 'care'}:
            self.attempt(event)
        if not hasattr(event, 'send') or getattr(event, '_agent_delivery_tracker', None) is self:
            return
        original = event.send
        delivery = self

        async def send(message, *args, **kwargs):
            item = delivery.attempt(event)
            token = CURRENT_REPLY.set(item)
            try:
                return await original(message, *args, **kwargs)
            finally:
                CURRENT_REPLY.reset(token)
        send._agent_delivery_tracking = True
        event.send = send
        event._agent_delivery_tracker = self

    def draft(self, event, text, generated):
        item = self.attempt(event)
        self.db.execute('UPDATE reply_attempts SET draft=?,generated=?,updated=? WHERE id=?', (safe(text), safe(generated), time.time(), item['id']))
        self.db.commit()

    def prepare(self, event, text):
        item = self.attempt(event)
        prior = self.db.execute('SELECT generated,prepared FROM reply_attempts WHERE id=?', (item['id'],)).fetchone()
        if prior and prior['generated'] and self.db.execute('SELECT 1 FROM reply_send_units WHERE attempt_id=? LIMIT 1', (item['id'],)).fetchone():
            return
        self.db.execute("UPDATE reply_attempts SET prepared=?,state=CASE WHEN state='draft' THEN 'prepared' ELSE state END,updated=? WHERE id=?", (safe(text), time.time(), item['id']))
        self.db.commit()

    def route(self, platform, action, params):
        if action == 'send_msg':
            action = 'send_group_msg' if params.get('group_id') else 'send_private_msg'
        if action == 'send_group_msg':
            target = str(params.get('group_id') or '')
            group = target
            if target not in {str(x) for x in self.config.get('group_ids', [])}:
                return None
            session = platform + ':GroupMessage:' + target
        elif action == 'send_private_msg':
            target = str(params.get('user_id') or '')
            group = ''
            if target not in {str(x) for x in self.config.get('private_user_ids', [])}:
                return None
            session = platform + ':FriendMessage:' + target
        else:
            return None
        current = CURRENT_REPLY.get()
        if current and current['key'][1] == session:
            domain = current['key'][0]
            attempt_id = current['id']
            source = current['key'][2]
        else:
            domains = self.db.execute('SELECT DISTINCT domain FROM messages WHERE substr(session,1,?)=? LIMIT 2', (len(platform) + 1, platform + ':')).fetchall()
            if len(domains) != 1:
                return None
            domain = domains[0][0]
            attempt_id = ''
            source = ''
        return {'domain': domain, 'session': session, 'group': group, 'attempt_id': attempt_id, 'source_id': source, 'text': safe(plain(params.get('message'))), 'current': current if attempt_id else None}

    def begin(self, platform, action, params):
        unit = self.route(platform, action, params)
        if not unit:
            return None
        pacing = getattr(self, 'topic_pacing', None)
        if pacing is not None and (not pacing.permit_send(unit)):
            raise OutboundSkipped()
        self.guard_submission(unit)
        unit['id'] = uuid.uuid4().hex
        stamp = time.time()
        self.db.execute('INSERT INTO reply_send_units(id,attempt_id,domain,session,source_id,text,state,created,updated) VALUES(?,?,?,?,?,?,?,?,?)', (unit['id'], unit['attempt_id'], unit['domain'], unit['session'], unit['source_id'], unit['text'], 'submitted', stamp, stamp))
        self.db.commit()
        return unit

    def guard_submission(self, unit):
        if not unit.get('attempt_id') or not unit.get('text'):
            return
        row = self.db.execute('SELECT prepared FROM reply_attempts WHERE id=?', (unit['attempt_id'],)).fetchone()
        if not row or not row['prepared']:
            return
        checks = [unit['attempt_id']]
        current = unit.get('current') or {}
        if current.get('kind', 'normal') == 'normal' and unit.get('source_id'):
            checks.extend((r[0] for r in self.db.execute("SELECT id FROM reply_attempts WHERE domain=? AND session=? AND source_id=?\n                AND id<>? AND generated<>'' AND prepared<>'' AND created>?", (unit['domain'], unit['session'], unit['source_id'], unit['attempt_id'], time.time() - 21600))))
        for ident in checks:
            if ident != unit['attempt_id'] and (not self.covers_source(ident, unit['source_id'])):
                continue
            attempt = self.db.execute('SELECT prepared FROM reply_attempts WHERE id=?', (ident,)).fetchone()
            states = [r[0] for r in self.db.execute('SELECT state FROM reply_send_units WHERE attempt_id=?', (ident,))]
            receipts = [r[0] for r in self.db.execute('SELECT text FROM reply_deliveries WHERE attempt_id=? ORDER BY at,rowid', (ident,))]
            delivered = ''.join(receipts)
            complete = bool(delivered and compact(delivered) == compact(attempt['prepared']))
            uncertain = any((s in {'submitted', 'unknown'} for s in states))
            prior_partial = bool(ident != unit['attempt_id'] and delivered)
            sent = compact(delivered)
            expected = compact(attempt['prepared'])
            next_text = compact(unit['text'])
            replayed_prefix = bool(sent and expected.startswith(sent) and (not expected[len(sent):].startswith(next_text)) and any((compact(text) == next_text for text in receipts)))
            if complete or uncertain or prior_partial or replayed_prefix:
                logging.getLogger(__name__).info('[AgentReplyTurn] suppressed duplicate or uncertain batch submission before native API')
                raise DuplicateReply() if complete or replayed_prefix else OutboundSkipped()

    def covers_source(self, attempt, source):
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reply_receipt_targets'").fetchone():
            return True
        return not self.db.execute('SELECT 1 FROM reply_deliveries d JOIN reply_receipt_targets t\n            ON t.domain=d.domain AND t.session=d.session AND t.receipt_id=d.receipt\n            WHERE d.attempt_id=? AND t.target_id<>? LIMIT 1', (attempt, str(source))).fetchone()

    def completed_source(self, domain, session, source):
        for row in self.db.execute("SELECT id FROM reply_attempts WHERE domain=? AND session=? AND source_id=?\n            AND state='confirmed' AND generated<>'' AND prepared<>'' AND created>?", (domain, session, str(source), time.time() - 21600)):
            if self.covers_source(row['id'], source):
                return True
        return False

    def finish(self, unit, result=None, *, raised=False):
        if not unit:
            return
        previous = self.db.execute('SELECT state FROM reply_send_units WHERE id=?', (unit['id'],)).fetchone()
        if previous and previous['state'] == 'confirmed':
            return
        stamp = time.time()
        failed = isinstance(result, dict) and (result.get('status') == 'failed' or result.get('retcode', 0) not in (0, None))
        data = result.get('data', result) if isinstance(result, dict) else {}
        receipt = str(data.get('message_id') or '') if isinstance(data, dict) else ''
        state = 'failed' if failed else 'confirmed' if receipt and (not raised) else 'unknown'
        self.db.execute('UPDATE reply_send_units SET state=?,receipt=?,updated=? WHERE id=?', (state, receipt if state == 'confirmed' else '', stamp, unit['id']))
        inserted = False
        if state == 'confirmed':
            inserted = bool(self.db.execute('INSERT OR IGNORE INTO reply_deliveries VALUES(?,?,?,?,?,?,?)', (unit['domain'], unit['session'], receipt, unit['attempt_id'], unit['source_id'], unit['text'], stamp)).rowcount)
        self.db.commit()
        pacing = getattr(self, 'topic_pacing', None)
        if inserted and pacing is not None:
            try:
                pacing.confirm(unit)
            except Exception:
                logging.getLogger(__name__).warning('[AgentTopicPacing] receipt topic update deferred')
        if state == 'confirmed':
            stored = self.db.execute('SELECT text FROM reply_deliveries WHERE domain=? AND session=? AND receipt=?', (unit['domain'], unit['session'], receipt)).fetchone()
            if stored and stored[0]:
                self.brain.record(unit['domain'], unit['session'], 'sent:' + receipt, unit['domain'].split(':', 1)[-1], '当前角色', 'assistant', stored[0], unit['group'], now=stamp)
            if inserted and unit['text'] and self.character:
                current = unit.get('current')
                query = str(current['event'].message_str or '') if current else ''
                self.character.record(unit['domain'], unit['session'], receipt, unit['text'], unit['group'], self.config.get('group_ids', []), query=query, allow_private_self=not bool(unit['group']))
        commitments = getattr(self, 'commitments', None)
        if inserted and unit['text'] and commitments:
            current = unit.get('current')
            query = str(current['event'].message_str or '') if current else ''
            if unit['attempt_id']:
                previous = self.db.execute('SELECT text FROM reply_deliveries WHERE attempt_id=? AND receipt<>? ORDER BY at DESC,rowid DESC LIMIT 3', (unit['attempt_id'], receipt)).fetchall()
                query += '\n' + '\n'.join((r[0][:160] for r in reversed(previous) if not re.search('^[你他她]|[？?吗]', r[0])))
            commitments.observe(unit['domain'], unit['session'], receipt, unit['text'], unit['group'], query=query, source_at=stamp)
        if unit['attempt_id']:
            self.refresh(unit['attempt_id'])

    def refresh(self, ident, *, ended=False):
        row = self.db.execute('SELECT prepared FROM reply_attempts WHERE id=?', (ident,)).fetchone()
        units = self.db.execute('SELECT state FROM reply_send_units WHERE attempt_id=?', (ident,)).fetchall()
        confirmed = self.db.execute('SELECT text FROM reply_deliveries WHERE attempt_id=? ORDER BY at,rowid', (ident,)).fetchall()
        if not row:
            return None
        states = [r[0] for r in units]
        actual = '\n'.join((r[0] for r in confirmed))
        if confirmed and ended and states and all((s == 'confirmed' for s in states)) and (not row[0] or compact(actual) == compact(row[0])):
            state = 'confirmed'
        elif confirmed:
            state = 'partial'
        elif any((s in {'unknown', 'submitted'} for s in states)):
            state = 'unknown'
        elif states:
            state = 'failed'
        else:
            state = 'prepared' if row[0] else 'draft'
        self.db.execute('UPDATE reply_attempts SET state=?,updated=? WHERE id=?', (state, time.time(), ident))
        self.db.commit()
        return {'state': state, 'text': actual, 'receipts': len(confirmed)}

    def observe_history(self, domain, session, group, receipt, text, at):
        if not receipt:
            return
        text = safe(text)
        self.db.execute('INSERT OR IGNORE INTO reply_deliveries VALUES(?,?,?,?,?,?,?)', (domain, session, str(receipt), '', '', text, at))
        self.db.commit()
        legacy = self.db.execute("SELECT 1 FROM messages WHERE domain=? AND session=? AND role='assistant' AND message_id=?", (domain, session, str(receipt))).fetchone()
        if text and (not legacy):
            self.brain.record(domain, session, 'sent:' + str(receipt), domain.split(':', 1)[-1], '当前角色', 'assistant', text, group, now=at)

    def ended(self, event):
        item = getattr(event, '_agent_delivery_attempt', None)
        if not isinstance(item, dict) or item.get('key') != self.key(event):
            return None
        return self.refresh(item['id'], ended=True)

    def previous_replies(self, domain, session, source, limit=4):
        return [r[0] for r in self.db.execute("SELECT text FROM messages m WHERE domain=? AND session=? AND role='assistant' AND message_id<>? AND created>? AND NOT EXISTS(SELECT 1 FROM reply_deliveries d WHERE d.domain=m.domain AND d.session=m.session AND 'sent:'||d.receipt=m.message_id AND d.source_id=?) ORDER BY created DESC,id DESC LIMIT ?", (domain, session, source, time.time() - 21600, source, limit))]

    def reconcile(self, request, domain, session):
        """Correct known new draft entries in the next request, not stored history.

        Preserve tool-call protocol and ambiguous repeated text. No matching or
        authority is inferred across sessions; legacy history remains untouched.
        """
        rows = self.db.execute('SELECT id,draft,generated,prepared FROM reply_attempts WHERE domain=? AND session=? AND created>? ORDER BY created DESC LIMIT 80', (domain, session, time.time() - 21600)).fetchall()
        candidates = {}
        for row in rows:
            delivered = self.db.execute('SELECT text FROM reply_deliveries WHERE attempt_id=? AND session=? ORDER BY at,rowid', (row[0], session)).fetchall()
            actual = '\n'.join((r[0] for r in delivered))
            for text in {row[1], row[2], row[3]}:
                if text:
                    candidates.setdefault(text, set()).add(actual)
        result = []
        for message in list(request.contexts or []):
            if not isinstance(message, dict) or message.get('role') != 'assistant' or message.get('tool_calls'):
                result.append(message)
                continue
            text = message.get('content')
            choices = candidates.get(text) if isinstance(text, str) else None
            if choices and len(choices) == 1:
                actual = next(iter(choices))
                if actual:
                    result.append({**message, 'content': actual})
            else:
                result.append(message)
        request.contexts = result
