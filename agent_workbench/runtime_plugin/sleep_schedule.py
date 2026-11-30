"""Persist one fictional wake/attendance choice per campus day, without rerolls."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import hashlib
import json
DEFAULTS = {'no_morning_sleep_in_probability': 0.0, 'early_class_oversleep_probability': 0.0}

def choose(entries, seed, settings):
    sleep=next((r for r in setting('schedule.routines',[]) if r['kind']=='sleep'),None)
    end=sleep['end'] if sleep else None
    wake=int(end[:2])*60+int(end[3:]) if end else None
    return {'mode':'configured' if sleep else 'unconfigured','wake_minute':wake,'missed_course':None,'probabilities':{}}

class SleepSchedule:

    def __init__(self, db):
        self.db = db
        db.execute('CREATE TABLE IF NOT EXISTS character_sleep_decisions(domain TEXT,date TEXT,payload TEXT,created TEXT,PRIMARY KEY(domain,date))')
        db.commit()

    def settings(self, domain):
        row = self.db.execute('SELECT rules FROM character_life_policy WHERE domain=?', (domain,)).fetchone()
        stored = json.loads(row[0]) if row else {}
        return {k: float(stored.get(k, v)) if isinstance(stored.get(k, v), (int, float)) and 0 <= stored.get(k, v) <= 1 else v for k, v in DEFAULTS.items()}

    def decision(self, domain, day, entries, now):
        row = self.db.execute('SELECT payload FROM character_sleep_decisions WHERE domain=? AND date=?', (domain, day.isoformat())).fetchone()
        if row:
            value = json.loads(row[0])
            if day > now.date():
                original = dict(value)
                if value.get('missed_course') not in entries:
                    value = {**value, 'missed_course': None}
                    if value['mode'] == 'overslept_early_class':
                        value['mode'] = 'normal'
                attended = [e for e in entries if e != value.get('missed_course')]
                if attended:
                    first = attended[0]['start']
                    limit = int(first[:2]) * 60 + int(first[3:]) - 55
                    if value['wake_minute'] > limit:
                        value = {**value, 'wake_minute': max(0, limit), 'mode': 'normal' if not value.get('missed_course') else value['mode']}
                if value != original:
                    self.db.execute('UPDATE character_sleep_decisions SET payload=? WHERE domain=? AND date=?', (json.dumps(value, ensure_ascii=False), domain, day.isoformat()))
            return value
        value = choose(entries, domain + ':' + day.isoformat(), self.settings(domain))
        existing = self.db.execute('SELECT blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, day.isoformat())).fetchone()
        if existing and day <= now.date():
            blocks = json.loads(existing[0])
            wake = next((b['end'] for b in blocks if b['start'] == 0 and b['kind'] == 'sleep'), 0)
            value = {**value, 'mode': 'preserved_existing_day', 'wake_minute': wake, 'missed_course': None}
        if day >= now.date():
            self.db.execute('INSERT INTO character_sleep_decisions VALUES(?,?,?,?)', (domain, day.isoformat(), json.dumps(value, ensure_ascii=False), now.isoformat()))
        return value

    def read(self, domain, date):
        return saved_sleep(self.db, domain, date)

def saved_sleep(db, domain, date):
    import sqlite3
    try:
        row = db.execute('SELECT payload FROM character_sleep_decisions WHERE domain=? AND date=?', (domain, date)).fetchone()
        plan = db.execute('SELECT blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, date)).fetchone()
    except sqlite3.OperationalError:
        return None
    if not row:
        return None
    value = json.loads(row[0])
    if plan:
        blocks = json.loads(plan[0])
        wake = next((b['end'] for b in blocks if b['start'] == 0 and b['kind'] == 'sleep'), 0)
        missed = value.get('missed_course')
        attended = missed and any((b['kind'] == 'course' and b['label'] == missed['name'] and (b['start'] == int(missed['start'][:2]) * 60 + int(missed['start'][3:])) for b in blocks))
        if wake != value['wake_minute'] or attended:
            return {**value, 'mode': 'preserved_manual_day', 'wake_minute': wake, 'missed_course': None}
    return value
