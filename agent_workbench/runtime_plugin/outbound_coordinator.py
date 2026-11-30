"""Session-local send arbitration. No message bodies, retries or authority inference."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio
import contextvars
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass

class OutboundSkipped(Exception):
    """Nothing was submitted; callers must not record a successful send."""
    agent_not_submitted = True

@dataclass
class Intent:
    ident: str
    session: str
    kind: str
    version: int
    deadline: float
    guard: object = None
    recall_exception: bool = False

class OutboundCoordinator:
    LOW = {'proactive', 'care'}
    PRIORITY = {'management': 0, 'normal': 10, 'followup': 15, 'poke': 20, 'repeat': 20, 'proactive': 30, 'care': 30}

    def __init__(self, db, allowed, *, lease_seconds=180, queue_seconds=20):
        self.db = db
        self.allowed = allowed
        self.lease_seconds = lease_seconds
        self.queue_seconds = queue_seconds
        self.closed = False
        self.current = contextvars.ContextVar('agent_outbound_intent', default=None)
        self.versions = {}
        self.seen = OrderedDict()
        self.busy = {}
        self.queues = {}
        self.running = set()
        self.condition = asyncio.Condition()
        self.serial = 0
        self.pending_repeats = set()
        db.execute('CREATE TABLE IF NOT EXISTS outbound_jobs (\n            id TEXT PRIMARY KEY, session TEXT, kind TEXT, version INTEGER,\n            state TEXT, created REAL, updated REAL)')
        db.execute('CREATE TABLE IF NOT EXISTS outbound_submissions (\n            id TEXT PRIMARY KEY, job_id TEXT, state TEXT, updated REAL)')
        db.execute("UPDATE outbound_submissions SET state='unknown',updated=? WHERE state='submitted'", (time.time(),))
        db.execute("UPDATE outbound_jobs SET state=CASE WHEN state='submitted' THEN 'unknown' ELSE 'expired' END,updated=? WHERE state IN ('ready','waiting','submitted')", (time.time(),))
        db.commit()

    def _state(self, job, state):
        self.db.execute('UPDATE outbound_jobs SET state=?,updated=? WHERE id=?', (state, time.time(), job.ident))
        self.db.commit()

    def observe(self, event):
        if getattr(event, 'get_extra', lambda k: None)('_betterchat_proactive'):
            return
        session = str(event.unified_msg_origin)
        ident = str(getattr(event.message_obj, 'message_id', '') or '')
        if not ident:
            return
        key = (session, ident)
        if key in self.seen:
            return
        self.seen[key] = None
        while len(self.seen) > 4096:
            self.seen.popitem(last=False)
        self.versions[session] = self.versions.get(session, 0) + 1

    def create(self, kind, session, guard=None):
        job = Intent(uuid.uuid4().hex, str(session), kind, self.versions.get(str(session), 0), time.monotonic() + self.lease_seconds, guard)
        now = time.time()
        self.db.execute('INSERT INTO outbound_jobs VALUES(?,?,?,?,?,?,?)', (job.ident, job.session, kind, job.version, 'ready', now, now))
        self.db.commit()
        return job

    def normal(self, event):
        inherited = self.current.get()
        if inherited and inherited.session == str(event.unified_msg_origin) and (inherited.kind in self.LOW):
            event._agent_outbound_intent = inherited
            return inherited
        job = getattr(event, '_agent_outbound_intent', None)
        if job and job.kind in self.LOW:
            self.current.set(job)
            return job
        if not job or time.monotonic() >= job.deadline:
            job = self.create('normal', event.unified_msg_origin)
            event._agent_outbound_intent = job
        self.busy[job.ident] = job
        self.current.set(job)
        return job

    def bind(self, event):
        job = getattr(event, '_agent_outbound_intent', None)
        if job:
            self.current.set(job)

    def finish(self, event):
        job = getattr(event, '_agent_outbound_intent', None)
        if job:
            self.busy.pop(job.ident, None)
        if job:
            self._summarize(job)
        if self.current.get() is job:
            self.current.set(None)

    def _valid(self, job):
        return not self.closed and time.monotonic() < job.deadline and (self.allowed(job.session) or (job.kind == 'management' and job.recall_exception)) and (job.kind not in self.LOW | {'repeat'} or self.versions.get(job.session, 0) == job.version) and (job.guard is None or job.guard())

    def checkpoint(self):
        job = self.current.get()
        if job and (not self._valid(job)):
            self._state(job, 'cancelled')
            raise OutboundSkipped()

    def delivery_state(self):
        job = self.current.get()
        if job is None:
            return None
        rows = [r[0] for r in self.db.execute("SELECT state FROM outbound_submissions WHERE job_id=? AND state<>'suppressed'", (job.ident,))]
        if not rows:
            return None
        if all((s == 'delivered' for s in rows)):
            return 'delivered'
        return 'partial' if 'delivered' in rows else 'unknown' if 'unknown' in rows else 'failed'

    def _normal_busy(self, session):
        now = time.monotonic()
        for ident, job in list(self.busy.items()):
            if job.deadline <= now:
                self.busy.pop(ident, None)
        return any((job.session == session for job in self.busy.values()))

    async def run(self, kind, session, callback, guard=None, dedupe_key=None):
        job = self.create(kind, session, guard)
        repeat_key = (str(session), dedupe_key) if kind == 'repeat' and dedupe_key is not None else None
        if repeat_key and repeat_key in self.pending_repeats:
            self._state(job, 'cancelled')
            return (False, None)
        if not self._valid(job) or (kind in self.LOW and self._normal_busy(job.session)):
            self._state(job, 'cancelled')
            return (False, None)
        if repeat_key:
            self.pending_repeats.add(repeat_key)
        token = self.current.set(job)
        try:
            return (True, await callback())
        except OutboundSkipped:
            return (False, None)
        finally:
            self.current.reset(token)
            if repeat_key:
                self.pending_repeats.discard(repeat_key)
            self._summarize(job)

    def _summarize(self, job, fallback='cancelled'):
        states = [r[0] for r in self.db.execute('SELECT state FROM outbound_submissions WHERE job_id=?', (job.ident,))]
        if states and all((s == 'suppressed' for s in states)):
            self._state(job, 'cancelled')
            return
        states = [s for s in states if s != 'suppressed']
        if not states:
            row = self.db.execute('SELECT state FROM outbound_jobs WHERE id=?', (job.ident,)).fetchone()
            if row and row[0] in {'ready', 'waiting'}:
                self._state(job, fallback)
            return
        row = self.db.execute('SELECT state FROM outbound_jobs WHERE id=?', (job.ident,)).fetchone()
        cancelled = row and row[0] in {'cancelled', 'expired', 'partial'}
        state = 'delivered' if all((s == 'delivered' for s in states)) and (not cancelled) else 'partial' if 'delivered' in states else 'unknown' if any((s in {'unknown', 'submitted'} for s in states)) else 'cancelled' if all((s == 'cancelled' for s in states)) else 'failed'
        self._state(job, state)

    @staticmethod
    def outcome(result):
        if result is False:
            return 'failed'
        if isinstance(result, dict):
            if result.get('status') == 'failed' or result.get('retcode', 0) not in (0, None):
                return 'failed'
            data = result.get('data', result)
            if isinstance(data, dict) and data.get('message_id'):
                return 'delivered'
        return 'unknown'

    async def submit(self, session, send, *, kind=None, guard=None, recall_exception=False):
        job = self.current.get()
        own = not job or job.session != session or (kind is not None and job.kind != kind)
        if own:
            job = self.create(kind or 'normal', session, guard)
            job.recall_exception = bool(recall_exception and kind == 'management' and (guard is not None))
        self.serial += 1
        entry = (self.PRIORITY.get(job.kind, 10), self.serial, job.ident)
        queue = self.queues.setdefault(session, [])
        queue.append(entry)
        deadline = min(job.deadline, time.monotonic() + self.queue_seconds)
        acquired = False
        submitted = False
        unit = uuid.uuid4().hex
        self._state(job, 'waiting')
        try:
            async with self.condition:
                while True:
                    if not self._valid(job) or (guard is not None and (not guard())):
                        self._state(job, 'cancelled')
                        raise OutboundSkipped()
                    if time.monotonic() >= deadline:
                        self._state(job, 'expired')
                        raise OutboundSkipped()
                    blocked = job.kind in self.LOW and self._normal_busy(session)
                    if not blocked and session not in self.running and (entry == min(queue)):
                        self.running.add(session)
                        acquired = True
                        break
                    try:
                        await asyncio.wait_for(self.condition.wait(), min(0.1, deadline - time.monotonic()))
                    except asyncio.TimeoutError:
                        pass
            self._state(job, 'submitted')
            submitted = True
            self.db.execute('INSERT INTO outbound_submissions VALUES(?,?,?,?)', (unit, job.ident, 'submitted', time.time()))
            self.db.commit()
            result = await send()
            self.db.execute('UPDATE outbound_submissions SET state=?,updated=? WHERE id=?', (self.outcome(result), time.time(), unit))
            self.db.commit()
            self._summarize(job)
            return result
        except BaseException as exc:
            if submitted:
                state = 'suppressed' if getattr(exc, 'agent_duplicate_batch', False) else 'cancelled' if getattr(exc, 'agent_not_submitted', False) else 'unknown'
                self.db.execute('UPDATE outbound_submissions SET state=?,updated=? WHERE id=?', (state, time.time(), unit))
                self.db.commit()
                self._summarize(job)
            else:
                self._summarize(job)
            raise
        finally:
            if entry in queue:
                queue.remove(entry)
            if not queue:
                self.queues.pop(session, None)
            if acquired:
                async with self.condition:
                    self.running.discard(session)
                    self.condition.notify_all()

    def stop(self):
        self.closed = True
        self.busy.clear()
