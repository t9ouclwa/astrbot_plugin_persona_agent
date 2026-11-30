"""Durable plan-change evidence, separate from generated text and QQ delivery."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

def plan_version(revision, blocks):
    return hashlib.sha256((str(revision) + '\n' + blocks).encode()).hexdigest()

class PlanChanges:
    STATES = {'draft', 'pending', 'saved', 'verified', 'failed', 'superseded', 'expired'}

    def __init__(self, db):
        self.db = db
        db.executescript("\n        CREATE TABLE IF NOT EXISTS day_plan_changes(\n          id TEXT PRIMARY KEY,session TEXT,source_id TEXT,actor TEXT,domain TEXT,date TEXT,\n          start INTEGER,end INTEGER,label TEXT,location TEXT,before_version TEXT,\n          after_version TEXT DEFAULT '',state TEXT,reason TEXT DEFAULT '',\n          created REAL,updated REAL,UNIQUE(session,source_id));\n        CREATE TABLE IF NOT EXISTS day_plan_change_events(\n          id INTEGER PRIMARY KEY,change_id TEXT,state TEXT,reason TEXT,at REAL);\n        CREATE INDEX IF NOT EXISTS plan_change_source ON day_plan_changes(session,source_id);\n        ")
        db.commit()

    def get(self, session, source):
        r = self.db.execute('SELECT * FROM day_plan_changes WHERE session=? AND source_id=?', (session, source)).fetchone()
        return dict(r) if r else None

    def by_id(self, ident):
        r = self.db.execute('SELECT * FROM day_plan_changes WHERE id=?', (ident,)).fetchone()
        return dict(r) if r else None

    def state(self, ident, state, reason='', *, commit=True):
        if state not in self.STATES:
            raise ValueError('Unknown plan change state')
        old = self.by_id(ident)
        if not old:
            return
        if old['state'] == state and old['reason'] == reason:
            return
        self.db.execute('UPDATE day_plan_changes SET state=?,reason=?,updated=? WHERE id=?', (state, reason, time.time(), ident))
        self.db.execute('INSERT INTO day_plan_change_events(change_id,state,reason,at) VALUES(?,?,?,?)', (ident, state, reason, time.time()))
        if commit:
            self.db.commit()

    def draft(self, snap, actor):
        old = self.get(snap['session'], snap['source_id'])
        if old:
            if any((old[k] != snap[k] for k in ('domain', 'date'))) or old['actor'] != str(actor):
                raise ValueError('Plan change source identity mismatch')
            return old
        ident = uuid.uuid4().hex
        now = time.time()
        self.db.execute('INSERT INTO day_plan_changes(id,session,source_id,actor,domain,date,before_version,state,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)', (ident, snap['session'], snap['source_id'], str(actor), snap['domain'], snap['date'], snap['version'], 'draft', now, now))
        self.db.execute('INSERT INTO day_plan_change_events(change_id,state,reason,at) VALUES(?,?,?,?)', (ident, 'draft', 'owner_request', now))
        self.db.commit()
        return self.by_id(ident)

    def pending(self, ident, start, end, label, location):
        old = self.by_id(ident)
        if not old or old['state'] not in {'draft', 'failed'}:
            raise ValueError('Plan change is not writable')
        self.db.execute('UPDATE day_plan_changes SET start=?,end=?,label=?,location=? WHERE id=?', (start, end, label, location, ident))
        self.state(ident, 'pending', 'validated_target')

    def saved(self, ident, after_version):
        if self.by_id(ident)['state'] != 'pending':
            raise ValueError('Plan change not pending')
        self.db.execute('UPDATE day_plan_changes SET after_version=? WHERE id=?', (after_version, ident))
        self.state(ident, 'saved', 'transaction_write', commit=False)

    @staticmethod
    def matches(db, record):
        row = db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (record['domain'], record['date'])).fetchone()
        tt = db.execute('SELECT revision FROM character_timetable WHERE domain=?', (record['domain'],)).fetchone()
        if not row or not tt or row[0] != tt[0] or (plan_version(*row) != record['after_version']):
            return False
        return any((b['start'] <= record['start'] and b['end'] >= record['end'] and (b['label'] == record['label']) and (b['location'] == record['location']) for b in json.loads(row[1])))

    def verify(self, ident):
        if self.db.in_transaction:
            raise ValueError('Plan evidence requires a committed transaction')
        record = self.by_id(ident)
        if not record or record['state'] not in {'saved', 'verified'}:
            return False
        filename = self.db.execute('PRAGMA database_list').fetchone()[2]
        if filename:
            with closing(sqlite3.connect(Path(filename).resolve().as_uri() + '?mode=ro', uri=True)) as reader:
                valid = self.matches(reader, record)
        else:
            valid = self.matches(self.db, record)
        self.state(ident, 'verified' if valid else 'superseded', 'readback_ok' if valid else 'plan_changed')
        return valid

    def recover(self):
        for row in self.db.execute("SELECT id,state FROM day_plan_changes WHERE state IN ('draft','pending','saved')").fetchall():
            if row['state'] == 'saved':
                self.verify(row['id'])
            else:
                self.state(row['id'], 'expired', 'restart_without_replay')
