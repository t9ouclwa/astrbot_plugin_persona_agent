"""Source-backed revision journal. No model, tool, prompt or permission changes.

Native tables remain authoritative. Transactional triggers observe future writes;
bounded checkpoints import only the current legacy snapshot, never guessed past
reasons. A message delivery proves delivery, not the activity described in it.
"""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import hashlib
import sqlite3
import time
from .safety import SECRET, unsafe_memory
VERSION = '1'
KINDS = {'growth', 'memory', 'self_report', 'schedule', 'plan_change', 'send_attempt', 'delivery'}
STATES = {'candidate', 'active', 'inactive', 'planned', 'saved', 'attempted', 'failed', 'unknown', 'delivered'}
REVIEW_STATES = {'candidate', 'supported', 'opposed', 'corrected', 'resolved', 'withdrawn'}

def _spec(table, required, key, kind, topic, content, state, certainty, refs, *, session="''", actor="''", subject_type="'bot'", subject_id="'self'", at='NEW.updated'):
    return dict(table=table, required=set(required.split()), key=key, kind=kind, topic=topic, content=content, state=state, certainty=certainty, refs=refs, session=session, actor=actor, subject_type=subject_type, subject_id=subject_id, at=at)
SPECS = [_spec('growth_items', 'id domain kind topic content origin source_session source_sender source_id url active reviewed updated', 'CAST(NEW.id AS TEXT)', 'growth', 'NEW.topic', 'NEW.content', "CASE WHEN NEW.active=1 THEN 'active' WHEN NEW.reviewed=1 OR EXISTS(SELECT 1 FROM cognition_revisions p WHERE p.stream='growth_items' AND p.entity_key=CAST(NEW.id AS TEXT) AND p.domain=NEW.domain AND p.state='active') THEN 'inactive' ELSE 'candidate' END", "CASE WHEN NEW.kind='knowledge' THEN 'heard_unverified' WHEN NEW.kind='style' THEN 'expression_pattern' ELSE 'self_interpretation' END", "json_object('origin',NEW.origin,'source_id',NEW.source_id,'url',NEW.url,'kind',NEW.kind,'reviewed',NEW.reviewed)", session='NEW.source_session', actor='NEW.source_sender'), _spec('memories', 'id domain subject_type subject_id field content visibility source_session source_group source_sender source_message active updated', 'CAST(NEW.id AS TEXT)', 'memory', 'NEW.field', 'NEW.content', "CASE WHEN NEW.active=1 THEN 'active' ELSE 'inactive' END", "'stored_claim'", "json_object('visibility',NEW.visibility,'source_group',NEW.source_group,'source_message',NEW.source_message)", session='NEW.source_session', actor='NEW.source_sender', subject_type='NEW.subject_type', subject_id='NEW.subject_id'), _spec('character_journal', 'id domain session source_id text created evidence active', 'CAST(NEW.id AS TEXT)', 'self_report', "'角色自述'", 'NEW.text', "CASE WHEN NEW.active=1 THEN 'active' ELSE 'inactive' END", "'reported_not_executed'", "json_object('source_id',NEW.source_id,'native_evidence',NEW.evidence)", session='NEW.session', at='NEW.created'), _spec('character_day_plans', 'domain date revision blocks created', 'NEW.date', 'schedule', "NEW.date||' 当天计划'", 'NEW.blocks', "'planned'", "'plan_not_completion'", "json_object('date',NEW.date,'timetable_revision',NEW.revision)", at='0'), _spec('day_plan_changes', 'id domain session source_id actor date start end label location state reason created updated', 'NEW.id', 'plan_change', "NEW.date||' 日程变更'", "COALESCE(NEW.label,'尚未选择活动')", "CASE WHEN NEW.state IN ('saved','verified') THEN 'saved' WHEN NEW.state='pending' THEN 'attempted' WHEN NEW.state='failed' THEN 'failed' WHEN NEW.state IN ('superseded','expired') THEN 'inactive' ELSE 'candidate' END", "CASE WHEN NEW.state='verified' THEN 'plan_readback_verified' WHEN NEW.state='saved' THEN 'plan_write_recorded' ELSE 'plan_change_only' END", "json_object('source_id',NEW.source_id,'date',NEW.date,'start',NEW.start,'end',NEW.end,'location',NEW.location,'native_state',NEW.state,'native_reason',NEW.reason)", session='NEW.session', actor='NEW.actor'), _spec('reply_send_units', 'id domain session attempt_id source_id text state receipt created updated', 'NEW.id', 'send_attempt', "'消息发送尝试'", 'NEW.text', "CASE WHEN COALESCE(NEW.receipt,'')<>'' AND EXISTS(SELECT 1 FROM reply_deliveries d WHERE d.domain=NEW.domain AND d.session=NEW.session AND d.receipt=NEW.receipt AND d.attempt_id=NEW.attempt_id) THEN 'delivered' WHEN NEW.state='failed' THEN 'failed' WHEN NEW.state IN ('unknown','confirmed') THEN 'unknown' ELSE 'attempted' END", "CASE WHEN COALESCE(NEW.receipt,'')<>'' AND EXISTS(SELECT 1 FROM reply_deliveries d WHERE d.domain=NEW.domain AND d.session=NEW.session AND d.receipt=NEW.receipt AND d.attempt_id=NEW.attempt_id) THEN 'message_receipt_only' ELSE 'attempt_not_delivery' END", "json_object('attempt_id',NEW.attempt_id,'source_id',NEW.source_id,'native_state',NEW.state,'receipt',NEW.receipt)", session='NEW.session'), _spec('reply_deliveries', 'domain session receipt attempt_id source_id text at', 'json_array(NEW.session,NEW.receipt)', 'delivery', "'消息已送达'", 'NEW.text', "CASE WHEN COALESCE(NEW.receipt,'')<>'' THEN 'delivered' ELSE 'unknown' END", "CASE WHEN COALESCE(NEW.receipt,'')<>'' THEN 'message_receipt_only' ELSE 'missing_receipt' END", "json_object('attempt_id',NEW.attempt_id,'source_id',NEW.source_id,'receipt',NEW.receipt)", session='NEW.session', at='NEW.at')]

def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

class CognitionJournal:

    def __init__(self, db):
        self.db = db
        if db.in_transaction:
            raise ValueError('Initialize cognition outside a caller transaction')
        db.executescript('\n        CREATE TABLE IF NOT EXISTS cognition_revisions(\n          id INTEGER PRIMARY KEY,stream TEXT NOT NULL,entity_key TEXT NOT NULL,domain TEXT NOT NULL,\n          revision INTEGER NOT NULL,kind TEXT NOT NULL,topic TEXT NOT NULL,content TEXT NOT NULL,\n          state TEXT NOT NULL,certainty TEXT NOT NULL,subject_type TEXT NOT NULL,subject_id TEXT NOT NULL,\n          source_session TEXT NOT NULL,source_actor TEXT NOT NULL,refs TEXT NOT NULL,\n          occurred REAL NOT NULL,recorded REAL NOT NULL,reason TEXT NOT NULL,previous_id INTEGER,\n          UNIQUE(stream,entity_key,domain,revision));\n        CREATE INDEX IF NOT EXISTS cognition_entity ON cognition_revisions(stream,entity_key,domain,id);\n        CREATE INDEX IF NOT EXISTS cognition_domain_recent ON cognition_revisions(domain,id DESC);\n        CREATE TABLE IF NOT EXISTS cognition_links(\n          old_id INTEGER NOT NULL,new_id INTEGER NOT NULL,kind TEXT NOT NULL,at REAL NOT NULL,\n          PRIMARY KEY(old_id,new_id,kind));\n        CREATE TABLE IF NOT EXISTS cognition_evidence(\n          revision_id INTEGER NOT NULL,source_table TEXT NOT NULL,source_key TEXT NOT NULL,\n          source_domain TEXT NOT NULL,source_session TEXT NOT NULL,source_actor TEXT NOT NULL,\n          quote TEXT NOT NULL,relation TEXT NOT NULL,at REAL NOT NULL,\n          span_start INTEGER NOT NULL,span_end INTEGER NOT NULL,quote_hash TEXT NOT NULL,\n          PRIMARY KEY(revision_id,source_table,source_key,relation));\n        CREATE TABLE IF NOT EXISTS cognition_checkpoints(\n          stream TEXT PRIMARY KEY,last_rowid INTEGER NOT NULL DEFAULT 0,complete INTEGER NOT NULL DEFAULT 0);\n        CREATE TABLE IF NOT EXISTS cognition_reviews(\n          id INTEGER PRIMARY KEY,revision_id INTEGER NOT NULL,status TEXT NOT NULL,note TEXT NOT NULL,\n          reviewer TEXT NOT NULL,at REAL NOT NULL,previous_id INTEGER);\n        CREATE INDEX IF NOT EXISTS cognition_review_revision ON cognition_reviews(revision_id,id DESC);\n        CREATE TABLE IF NOT EXISTS cognition_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);\n        ')
        self.specs = []
        tables = _tables(db)
        for spec in SPECS:
            if spec['table'] not in tables:
                continue
            if spec['table'] == 'reply_send_units' and 'reply_deliveries' not in tables:
                continue
            columns = {r[1] for r in db.execute('PRAGMA table_info(' + spec['table'] + ')')}
            if not spec['required'] <= columns:
                continue
            self._install(spec)
            self.specs.append(spec)
        db.execute("INSERT OR REPLACE INTO cognition_meta VALUES('schema_version',?)", (VERSION,))
        db.commit()

    def _projection(self, spec, alias='NEW'):
        q = dict(spec)
        for name in ('key', 'topic', 'content', 'state', 'certainty', 'refs', 'session', 'actor', 'subject_type', 'subject_id', 'at'):
            q[name] = q[name].replace('NEW.', alias + '.')
        return q

    def _insert_sql(self, spec, alias='NEW', reason="'source_write'"):
        q = self._projection(spec, alias)
        same = "stream='{table}' AND entity_key=({key}) AND domain={alias}.domain".format(alias=alias, **q)
        now = "((julianday('now')-2440587.5)*86400.0)"
        return "INSERT INTO cognition_revisions(\n          stream,entity_key,domain,revision,kind,topic,content,state,certainty,subject_type,subject_id,\n          source_session,source_actor,refs,occurred,recorded,reason,previous_id)\n          SELECT '{table}',{key},{alias}.domain,\n            COALESCE((SELECT MAX(revision) FROM cognition_revisions WHERE {same}),0)+1,\n            '{kind}',COALESCE({topic},''),COALESCE({content},''),{state},{certainty},\n            COALESCE({subject_type},''),COALESCE({subject_id},''),COALESCE({session},''),COALESCE({actor},''),{refs},\n            COALESCE({at},0),{now},{reason},(SELECT MAX(id) FROM cognition_revisions WHERE {same})\n          {source} WHERE COALESCE({alias}.domain,'')<>'' AND NOT EXISTS(\n            SELECT 1 FROM cognition_revisions c WHERE {same_c} AND\n            c.id=(SELECT MAX(id) FROM cognition_revisions WHERE {same}) AND\n            c.topic=COALESCE({topic},'') AND c.content=COALESCE({content},'') AND\n            c.state=({state}) AND c.certainty=({certainty}) AND c.refs=({refs}) AND\n            c.subject_type=COALESCE({subject_type},'') AND c.subject_id=COALESCE({subject_id},'') AND\n            c.source_session=COALESCE({session},'') AND c.source_actor=COALESCE({actor},''))".format(alias=alias, same=same, same_c=same.replace('stream=', 'c.stream=').replace('entity_key=', 'c.entity_key=').replace('AND domain=', 'AND c.domain='), now=now, reason=reason, source='' if alias == 'NEW' else 'FROM ' + spec['table'] + ' ' + alias, **q)

    def _install(self, spec):
        table = spec['table']
        for verb in ('INSERT', 'UPDATE'):
            reason = "'source_created'" if verb == 'INSERT' else "'source_updated'"
            body = self._insert_sql(spec, reason=reason)
            self.db.execute('CREATE TRIGGER IF NOT EXISTS cognition_v1_' + table + '_' + verb.lower() + ' AFTER ' + verb + ' ON ' + table + ' BEGIN ' + body + '; END')
        key = spec['key'].replace('NEW.', 'OLD.')
        ids = "SELECT id FROM cognition_revisions WHERE stream='" + table + "' AND entity_key=(" + key + ') AND domain=OLD.domain'
        self.db.execute('CREATE TRIGGER IF NOT EXISTS cognition_v1_' + table + '_delete AFTER DELETE ON ' + table + ' BEGIN DELETE FROM cognition_evidence WHERE revision_id IN (' + ids + '); DELETE FROM cognition_reviews WHERE revision_id IN (' + ids + '); DELETE FROM cognition_links WHERE old_id IN (' + ids + ') OR new_id IN (' + ids + '); DELETE FROM cognition_revisions WHERE id IN (' + ids + '); END')
        self.db.execute('INSERT OR IGNORE INTO cognition_checkpoints(stream) VALUES(?)', (table,))
        if table == 'reply_deliveries' and 'reply_send_units' in _tables(self.db):
            units = next((s for s in SPECS if s['table'] == 'reply_send_units'))
            columns = {r[1] for r in self.db.execute('PRAGMA table_info(reply_send_units)')}
            if units['required'] <= columns:
                body = self._insert_sql(units, alias='s', reason="'receipt_join_confirmed'")
                self.db.execute('CREATE TRIGGER IF NOT EXISTS cognition_v1_receipt_join AFTER INSERT ON reply_deliveries BEGIN ' + body + ' AND s.domain=NEW.domain AND s.session=NEW.session AND s.receipt=NEW.receipt AND s.attempt_id=NEW.attempt_id; END')

    def backfill(self, limit=40):
        """Import at most limit current rows, retaining native times and values."""
        if isinstance(limit, bool) or not isinstance(limit, int) or (not 1 <= limit <= 200):
            raise ValueError('Invalid backfill batch')
        processed = 0
        with self.db:
            for spec in self.specs:
                checkpoint = self.db.execute('SELECT last_rowid,complete FROM cognition_checkpoints WHERE stream=?', (spec['table'],)).fetchone()
                if checkpoint[1] or processed >= limit:
                    continue
                size = min(8, limit - processed)
                rows = self.db.execute('SELECT rowid FROM ' + spec['table'] + ' WHERE rowid>? ORDER BY rowid LIMIT ?', (checkpoint[0], size)).fetchall()
                for row in rows:
                    sql = self._insert_sql(spec, alias='s', reason="'legacy_snapshot_no_inferred_history'")
                    self.db.execute(sql + ' AND s.rowid=?', (row[0],))
                    self.db.execute('UPDATE cognition_checkpoints SET last_rowid=? WHERE stream=?', (row[0], spec['table']))
                    processed += 1
                if len(rows) < size:
                    self.db.execute('UPDATE cognition_checkpoints SET complete=1 WHERE stream=?', (spec['table'],))
        return processed

    def latest(self, stream, entity, domain):
        row = self.db.execute('SELECT * FROM cognition_revisions WHERE stream=? AND entity_key=? AND domain=? ORDER BY id DESC LIMIT 1', (stream, str(entity), domain)).fetchone()
        return dict(row) if row else None

    def link_views(self, domain, old_ids, new_id):
        new = self.latest('growth_items', new_id, domain)
        if not new or new['state'] != 'active':
            return
        for ident in old_ids:
            old = self.latest('growth_items', ident, domain)
            if not old or old['id'] == new['id'] or old['topic'] != new['topic']:
                continue
            self.db.execute('INSERT OR IGNORE INTO cognition_links VALUES(?,?,?,?)', (old['id'], new['id'], 'superseded_by', time.time()))

    def attach_chat(self, ident, source, quote):
        native = self.db.execute("SELECT * FROM messages WHERE id=? AND domain=? AND session=? AND sender=? AND role='user'", (source['id'], source['domain'], source['session'], str(source['sender']))).fetchone()
        if not native or not quote or quote not in native['text'] or (len(quote) > 180):
            raise ValueError('Evidence quote does not match the attributed source')
        row = self.latest('growth_items', ident, source['domain'])
        if not row:
            raise ValueError('Evidence subject/source mismatch')
        start = native['text'].index(quote)
        self.db.execute('INSERT OR IGNORE INTO cognition_evidence(revision_id,source_table,source_key,source_domain,source_session,source_actor,quote,relation,at,span_start,span_end,quote_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (row['id'], 'messages', str(source['id']), source['domain'], source['session'], str(source['sender']), '', 'heard_or_inspired_not_verified', native['created'], start, start + len(quote), hashlib.sha256(quote.encode()).hexdigest()))

    def attach_exploration(self, ident, domain, run, topic):
        if not {'exploration_saves', 'exploration_knowledge'} <= _tables(self.db):
            return
        row = self.latest('growth_items', ident, domain)
        if not row:
            return
        materials = self.db.execute('SELECT k.id,k.content,k.checked FROM exploration_saves s\n            JOIN exploration_knowledge k ON k.id=s.knowledge_id\n            WHERE s.run_id=? AND k.topic=? AND k.active=1 ORDER BY k.id LIMIT 3', (run, topic)).fetchall()
        for item in materials:
            quote = item['content'][:180]
            self.db.execute('INSERT OR IGNORE INTO cognition_evidence(revision_id,source_table,source_key,source_domain,source_session,source_actor,quote,relation,at,span_start,span_end,quote_hash) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)', (row['id'], 'exploration_knowledge', str(item['id']), domain, 'public:web', '', '', 'read_material_not_gameplay', item['checked'], 0, len(quote), hashlib.sha256(quote.encode()).hexdigest()))

def _decoded(raw):
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (ValueError, TypeError):
        return {}

def _source_excerpt(db, evidence):
    e = dict(evidence)
    source = None
    if e['source_table'] == 'messages':
        source = db.execute("SELECT text AS content FROM messages WHERE id=? AND domain=? AND session=? AND sender=? AND role='user' AND created=?", (e['source_key'], e['source_domain'], e['source_session'], e['source_actor'], e['at'])).fetchone()
    elif e['source_table'] == 'exploration_knowledge':
        source = db.execute('SELECT content FROM exploration_knowledge WHERE id=? AND active=1', (e['source_key'],)).fetchone()
    quote = str(source['content'])[e['span_start']:e['span_end']] if source else ''
    if not source or hashlib.sha256(quote.encode()).hexdigest() != e['quote_hash']:
        quote = '来源原文已清理、停用或发生变化，不补编旧原话'
        e['available'] = False
    else:
        e['available'] = True
    e['quote'] = quote
    for field in ('quote_hash', 'span_start', 'span_end', 'source_domain', 'revision_id'):
        e.pop(field, None)
    return e

def write_review(db, row, status, note, reviewer, at=None):
    """Owner audit annotation only; never rewrites a fact or changes chat input."""
    if not isinstance(status, str) or status not in REVIEW_STATES or (not isinstance(note, str)) or (len(note) > 300):
        raise ValueError('审核状态或备注不正确')
    if SECRET.search(note) or unsafe_memory(note):
        raise ValueError('审核备注不保存密钥或操作指令')
    latest = db.execute('SELECT MAX(id) FROM cognition_revisions WHERE stream=? AND entity_key=? AND domain=?', (row['stream'], row['entity_key'], row['domain'])).fetchone()[0]
    if latest != row['id']:
        raise ValueError('原记录已有新版本，请刷新后审核')
    old = db.execute('SELECT * FROM cognition_reviews WHERE revision_id=? ORDER BY id DESC LIMIT 1', (row['id'],)).fetchone()
    if old and old['status'] == status and (old['note'] == note):
        return old['id']
    return db.execute('INSERT INTO cognition_reviews(revision_id,status,note,reviewer,at,previous_id) VALUES(?,?,?,?,?,?)', (row['id'], status, note, str(reviewer), time.time() if at is None else at, old['id'] if old else None)).lastrowid

def read_cognition(db, *, domain, actor='', session='', groups=(), owner=False, kind='', before=0, limit=25):
    """Read-only projection; owner=True is supplied only by authenticated console.

    No model-facing hook uses this in phase 1. Nonowner callers can only read
    same-session records; private evidence never becomes a public self-summary.
    """
    if kind and kind not in KINDS:
        raise ValueError('Unknown cognition kind')
    if not isinstance(owner, bool):
        raise ValueError('Owner access must be a trusted boolean')
    if isinstance(limit, bool) or not isinstance(limit, int) or (not 1 <= limit <= 40):
        raise ValueError('Invalid page size')
    if isinstance(before, bool) or not isinstance(before, int) or before < 0:
        raise ValueError('Invalid page cursor')
    if 'cognition_revisions' not in _tables(db):
        return {'items': [], 'next': 0, 'ready': False, 'note': '第一阶段记录尚未建立'}
    if not domain or (not owner and (not actor or not session)):
        return {'items': [], 'next': 0, 'ready': True, 'note': '没有可读取的会话范围'}
    clauses = ['c.domain=?']
    args = [domain]
    if not owner:
        if ':FriendMessage:' not in session and ':GroupMessage:' not in session:
            return {'items': [], 'next': 0, 'ready': True, 'note': '未识别的会话范围不开放读取'}
        if ':FriendMessage:' in session and session.rsplit(':FriendMessage:', 1)[1] != str(actor):
            return {'items': [], 'next': 0, 'ready': True, 'note': '会话身份不匹配'}
        if ':GroupMessage:' in session and session.rsplit(':GroupMessage:', 1)[1] not in {str(g) for g in groups}:
            return {'items': [], 'next': 0, 'ready': True, 'note': '没有群成员范围'}
        clauses.append('c.source_session=?')
        args.append(session)
        clauses.append("(c.source_actor='' OR c.source_actor=?)")
        args.append(str(actor))
    if kind:
        clauses.append('c.kind=?')
        args.append(kind)
    if before:
        clauses.append('c.id<?')
        args.append(before)
    clauses.append('NOT EXISTS(SELECT 1 FROM cognition_revisions n WHERE n.stream=c.stream AND n.entity_key=c.entity_key AND n.domain=c.domain AND n.id>c.id)')
    raw = db.execute('SELECT c.* FROM cognition_revisions c WHERE ' + ' AND '.join(clauses) + ' ORDER BY c.id DESC LIMIT ?', (*args, limit + 1)).fetchall()
    result = []
    for record in raw[:limit]:
        row = dict(record)
        if SECRET.search(row['topic'] + ' ' + row['content']) or unsafe_memory(row['topic'], row['content']):
            row['topic'] = '敏感记录'
            row['content'] = '此记录含有敏感或操作内容，审计视图不展示正文'
        row['refs'] = _decoded(row['refs']) if owner else {}
        if owner:
            row['reviews'] = [dict(r) for r in db.execute('SELECT r.revision_id,r.status,r.note,r.reviewer,r.at,c.revision\n                FROM cognition_reviews r JOIN cognition_revisions c ON c.id=r.revision_id\n                WHERE c.stream=? AND c.entity_key=? AND c.domain=? ORDER BY r.id DESC LIMIT 6', (row['stream'], row['entity_key'], domain))]
            for review in row['reviews']:
                if SECRET.search(review['note']) or unsafe_memory(review['note']):
                    review['note'] = '敏感备注已隐藏'
            row['review_status'] = next((r['status'] for r in row['reviews'] if r['revision_id'] == row['id']), 'candidate')
            history = db.execute('SELECT id,revision,content,state,certainty,reason,occurred,recorded FROM cognition_revisions WHERE stream=? AND entity_key=? AND domain=? ORDER BY id DESC LIMIT 8', (row['stream'], row['entity_key'], domain)).fetchall()
            row['history'] = [dict(h) for h in history]
            for h in row['history']:
                if SECRET.search(h['content']) or unsafe_memory(h['content']):
                    h['content'] = '敏感正文已隐藏'
            row['evidence'] = [_source_excerpt(db, e) for e in db.execute('SELECT * FROM cognition_evidence WHERE revision_id IN (SELECT id FROM cognition_revisions WHERE stream=? AND entity_key=? AND domain=?) ORDER BY at DESC LIMIT 6', (row['stream'], row['entity_key'], domain))]
            row['links'] = [dict(r) for r in db.execute('SELECT l.kind,o.topic old_topic,o.content old_content,n.content new_content\n                FROM cognition_links l JOIN cognition_revisions o ON o.id=l.old_id\n                JOIN cognition_revisions n ON n.id=l.new_id\n                WHERE o.domain=? AND n.domain=? AND ((o.stream=? AND o.entity_key=?) OR (n.stream=? AND n.entity_key=?)) LIMIT 6', (domain, domain, row['stream'], row['entity_key'], row['stream'], row['entity_key']))]
            for e in row['evidence']:
                if SECRET.search(e['quote']) or unsafe_memory(e['quote']):
                    e['quote'] = '敏感来源正文已隐藏'
            for link in row['links']:
                for name in ('old_topic', 'old_content', 'new_content'):
                    if SECRET.search(link[name]) or unsafe_memory(link[name]):
                        link[name] = '敏感正文已隐藏'
        else:
            row['source_actor'] = ''
            row['source_session'] = ''
            row['evidence'] = []
            row['history'] = []
            row['links'] = []
            row['reviews'] = []
            row['review_status'] = 'candidate'
        result.append(row)
    pending = db.execute('SELECT count(*) FROM cognition_checkpoints WHERE complete=0').fetchone()[0]
    return {'items': result, 'next': raw[limit - 1]['id'] if len(raw) > limit else 0, 'ready': True, 'backfill_pending': pending, 'note': '计划、已保存安排、角色自述、尝试和消息送达分别记录；消息回执只证明发出，不证明描述的生活活动实际完成。旧记录只导入现状，不补编改变原因。'}
