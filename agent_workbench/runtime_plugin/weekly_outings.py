"""Persist configured days without inventing a lifestyle, school, or outing quota."""
import json

class WeeklyOutings:

    def __init__(self, db, build_day, sleep=None):
        self.db, self.build_day, self.sleep = (db, build_day, sleep)

    def ensure(self, domain, now):
        stamp = now.date().isoformat()
        row = self.db.execute('SELECT days,revision FROM character_timetable WHERE domain=?', (domain,)).fetchone()
        if not row:
            return None
        saved = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, stamp)).fetchone()
        if saved and saved['revision'] == row['revision']:
            return json.loads(saved['blocks'])
        entries = json.loads(row['days']).get(str(now.weekday()), [])
        fresh = self.build_day(entries, domain + ':' + stamp)
        if saved:
            cutoff = now.hour * 60 + now.minute
            past = [{**b, 'end': min(cutoff, b['end'])} for b in json.loads(saved['blocks']) if b['start'] < cutoff]
            future = [{**b, 'start': max(cutoff, b['start'])} for b in fresh if b['end'] > cutoff]
            fresh = [b for b in past + future if b['start'] < b['end']]
            self.db.execute('INSERT INTO character_day_plan_history(domain,date,revision,blocks,changed) VALUES(?,?,?,?,?)', (domain, stamp, saved['revision'], saved['blocks'], now.isoformat()))
        self.db.execute('INSERT INTO character_day_plans VALUES(?,?,?,?,?) ON CONFLICT(domain,date) DO UPDATE SET revision=excluded.revision,blocks=excluded.blocks,created=excluded.created', (domain, stamp, row['revision'], json.dumps(fresh, ensure_ascii=False), now.isoformat()))
        self.db.commit()
        return fresh
