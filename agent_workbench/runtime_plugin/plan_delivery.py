"""Ephemeral, request-bound plan evidence checked after queueing, before QQ."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from contextvars import ContextVar
from dataclasses import dataclass
import re
import time
try:
    from .agent_shared.plan_changes import plan_version
    from .timetable import campus_now
except ImportError:
    from agent_shared.plan_changes import plan_version
    from timetable import campus_now
CURRENT_PLAN = ContextVar('agent_plan_delivery_certificate', default=None)

def compact(text):
    return re.sub('\\s+', '', str(text))

def wire_text(value):
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return ''
    return ''.join((str((x.get('data') or {}).get('text', '')) for x in value if isinstance(x, dict) and x.get('type') == 'text'))

@dataclass(frozen=True)
class PlanCertificate:
    session: str
    source_id: str
    job_id: str
    domain: str
    date: str
    version: str
    change_id: str
    text: str

class PlanDelivery:

    def __init__(self, db, changes):
        self.db = db
        self.changes = changes
        db.execute('CREATE TABLE IF NOT EXISTS day_plan_delivery_blocks(session TEXT,source_id TEXT,reason TEXT,created REAL,PRIMARY KEY(session,source_id))')
        db.commit()

    def rejected(self, cert, reason):
        self.db.execute('INSERT OR REPLACE INTO day_plan_delivery_blocks VALUES(?,?,?,?)', (cert.session, cert.source_id, reason, time.time()))
        self.db.commit()
        return False

    def cancelled(self, session, source):
        return bool(self.db.execute('SELECT 1 FROM day_plan_delivery_blocks WHERE session=? AND source_id=?', (str(session), str(source))).fetchone())

    def arm(self, session, source, job_id, view, text, change_id=''):
        cert = PlanCertificate(str(session), str(source), str(job_id), view['domain'], view['date'], view['version'], str(change_id), compact(text))
        CURRENT_PLAN.set(cert)
        return cert

    def clear(self):
        CURRENT_PLAN.set(None)

    def allow(self, platform, action, params, job_id='', kind='normal', now=None):
        cert = CURRENT_PLAN.get()
        if kind in {'repeat', 'poke', 'management'}:
            return True
        group = params.get('group_id')
        session = str(platform) + (':GroupMessage:' + str(group) if group else ':FriendMessage:' + str(params.get('user_id') or ''))
        if not cert or cert.session != session or cert.job_id != str(job_id):
            return True
        text = compact(wire_text(params.get('message')))
        if not text:
            return True
        if text not in cert.text:
            return self.rejected(cert, 'late_text_change')
        if cert.date != campus_now(now).date().isoformat():
            return self.rejected(cert, 'date_changed')
        row = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (cert.domain, cert.date)).fetchone()
        tt = self.db.execute('SELECT revision FROM character_timetable WHERE domain=?', (cert.domain,)).fetchone()
        valid = bool(row and tt and (row[0] == tt[0]) and (plan_version(*row) == cert.version))
        if cert.change_id:
            change = self.changes.by_id(cert.change_id)
            valid = bool(change and change['domain'] == cert.domain and (change['date'] == cert.date) and (change['after_version'] == cert.version) and self.changes.verify(cert.change_id) and valid)
        return valid or self.rejected(cert, 'plan_or_evidence_changed')
