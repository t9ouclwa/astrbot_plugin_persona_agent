"""Canonical local storage shared by the console and an explicit runtime bridge."""
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import json
import sqlite3
import time
from zoneinfo import ZoneInfo
from .config import defaults, dump, validate, changes, upgrade


class Conflict(ValueError):
    pass


class Store:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.root / "workbench.sqlite3"
        with closing(self.connect()) as db, db:
            db.executescript('''
CREATE TABLE IF NOT EXISTS config(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS config_audit(id INTEGER PRIMARY KEY,revision INTEGER,created REAL,changes TEXT);
CREATE TABLE IF NOT EXISTS runtime(id TEXT PRIMARY KEY,seen REAL,revision INTEGER,status TEXT);
CREATE TABLE IF NOT EXISTS memories(id TEXT PRIMARY KEY,subject TEXT,content TEXT,source TEXT,updated REAL,active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS interests(id TEXT PRIMARY KEY,topic TEXT,reason TEXT,source TEXT,updated REAL);
CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY,kind TEXT,title TEXT,body TEXT,url TEXT,created REAL);
CREATE TABLE IF NOT EXISTS usage(id TEXT PRIMARY KEY,kind TEXT,cost_micro INTEGER CHECK(cost_micro>=0),created REAL);
CREATE TABLE IF NOT EXISTS budget_calls(id TEXT PRIMARY KEY,kind TEXT,created REAL,reserved INTEGER,cost INTEGER,state TEXT,revision INTEGER,prices TEXT);
CREATE TABLE IF NOT EXISTS core_snapshots(kind TEXT PRIMARY KEY,payload TEXT,updated REAL);
CREATE TABLE IF NOT EXISTS emotion_history(id INTEGER PRIMARY KEY,created REAL,payload TEXT);
''')
            columns = {r[1] for r in db.execute('PRAGMA table_info(budget_calls)')}
            for name in ('token_reserved', 'token_cost', 'input_tokens', 'output_tokens', 'cached_tokens'):
                if name not in columns:
                    db.execute('ALTER TABLE budget_calls ADD COLUMN '+name+' INTEGER NOT NULL DEFAULT 0')
            db.execute("INSERT OR IGNORE INTO config VALUES(1,0,?)", (dump(defaults()),))
            row=db.execute('SELECT revision,payload FROM config WHERE id=1').fetchone()
            previous=json.loads(row['payload'])
            migrated=upgrade(previous)
            if previous!=migrated:
                revision=row['revision']+1
                db.execute('UPDATE config SET revision=?,payload=? WHERE id=1',(revision,dump(migrated)))
                db.execute('INSERT INTO config_audit(revision,created,changes) VALUES(?,?,?)',(revision,time.time(),dump(changes(previous,migrated))))
        self.path.chmod(0o600)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=5000")
        return db

    def snapshot(self):
        with closing(self.connect()) as db:
            row = db.execute("SELECT revision,payload FROM config WHERE id=1").fetchone()
            return {"revision": row["revision"], "config": json.loads(row["payload"])}

    def commit(self, revision, value):
        value = validate(value)
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT revision,payload FROM config WHERE id=1").fetchone()
            if type(revision) is not int or current["revision"] != revision:
                raise Conflict("配置已被其他操作更新，请重新加载后再保存")
            delta = changes(json.loads(current["payload"]), value)
            if not delta:
                return {"revision": revision, "changed": False}
            revision += 1
            db.execute("UPDATE config SET revision=?,payload=? WHERE id=1", (revision, dump(value)))
            db.execute("INSERT INTO config_audit(revision,created,changes) VALUES(?,?,?)", (revision, time.time(), dump(delta)))
            return {"revision": revision, "changed": True}

    def rows(self, sql, args=()):
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def overview(self, now=None):
        now = time.time() if now is None else now
        snap = self.snapshot()
        budget = snap["config"]["budget"]
        stamp = datetime.fromtimestamp(now, ZoneInfo(budget["timezone"]))
        start = stamp.replace(hour=0, minute=0, second=0, microsecond=0)
        end = start + timedelta(days=1)
        usage = self.rows("SELECT kind,sum(cost_micro) cost_micro,count(*) calls FROM (SELECT kind,cost_micro,created FROM usage WHERE id NOT IN (SELECT id FROM budget_calls) UNION ALL SELECT kind,cost cost_micro,created FROM budget_calls) WHERE created>=? AND created<? GROUP BY kind", (start.timestamp(), end.timestamp()))
        used = sum(row["cost_micro"] for row in usage)
        tokens = self.rows('SELECT coalesce(sum(token_cost),0) used,coalesce(sum(input_tokens),0) input,coalesce(sum(output_tokens),0) output,coalesce(sum(cached_tokens),0) cached FROM budget_calls WHERE created>=? AND created<?', (start.timestamp(), end.timestamp()))[0]
        limit = round(budget["daily_limit"] * 1000000)
        runtimes = self.rows("SELECT * FROM runtime ORDER BY seen DESC")
        for runtime in runtimes:
            runtime["status"] = json.loads(runtime["status"])
            runtime["online"] = 0 <= now - runtime["seen"] < 90
            runtime["config_applied"] = runtime["revision"] == snap["revision"]
        return {"revision": snap["revision"], "title": snap["config"]["console"]["title"],
                "role_name": snap["config"]["role"]["name"], "runtimes": runtimes,
                "counts": {"memories": len(self.memories()),
                           "interests": len(self.interests()),
                           "events": self.rows("SELECT count(*) n FROM events")[0]["n"]},
                "budget": {"day": start.date().isoformat(), "timezone": budget["timezone"], "currency": "CNY",
                           "limit_micro": limit, "used_micro": used, "remaining_micro": max(0, limit-used),
                           "cost_limit_enabled":budget['cost_limit_enabled'], "token_limit_enabled":budget['token_limit_enabled'],
                           "daily_token_limit":budget['daily_token_limit'], "tokens":tokens,
                           "resets_at": end.isoformat(), "components": usage,
                           "unconfirmed":self.rows("SELECT count(*) n FROM budget_calls WHERE created>=? AND created<? AND state IN ('reserved','unknown_result','unknown_usage')",(start.timestamp(),end.timestamp()))[0]['n']}}

    def core_view(self,kind):
        rows=self.rows('SELECT payload,updated FROM core_snapshots WHERE kind=?',(kind,))
        return {'ready':bool(rows),'updated':rows[0]['updated'] if rows else None,'data':json.loads(rows[0]['payload']) if rows else None}

    def emotion_history(self,hours=24):
        return [{'at':r['created'],'values':json.loads(r['payload'])} for r in self.rows('SELECT created,payload FROM emotion_history WHERE created>=? ORDER BY created LIMIT 2000',(time.time()-hours*3600,))]

    def memories(self):
        view=self.core_view('memories')
        if view['ready']:return view['data']
        return self.rows("SELECT * FROM memories WHERE active=1 ORDER BY updated DESC LIMIT 200")

    def interests(self):
        view=self.core_view('interests')
        if view['ready']:return view['data']
        return self.rows("SELECT * FROM interests ORDER BY updated DESC LIMIT 200")

    def events(self, kind=""):
        if kind:
            return self.rows("SELECT * FROM events WHERE kind=? ORDER BY created DESC LIMIT 200", (kind,))
        return self.rows("SELECT * FROM events ORDER BY created DESC LIMIT 200")

    def audit(self):
        return [{**r, "changes": json.loads(r["changes"])} for r in self.rows("SELECT * FROM config_audit ORDER BY id DESC LIMIT 100")]
