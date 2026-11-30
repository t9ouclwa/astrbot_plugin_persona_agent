"""Connect existing autonomous selection to bounded calendar edits and actual reply receipts."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from datetime import datetime
import hashlib, json, re, time
from .agent_shared.state import CAMPUS
from .agent_shared.initiative import setup, goal_allowed, fact_allowed, read_initiative
from .agent_shared.development import public_topic, topic_enabled, tables
from .agent_shared.safety import unsafe_memory, SECRET
from .day_plan_edit import clock, fingerprint
from .agent_shared.milestones import Milestones
GENERIC = re.compile('^(?:休息[，,、\\s]*(?:看看手机|刷(?:会儿|会)?手机)?|看看手机|刷(?:会儿|会)?手机|发呆|自由活动|空闲|随便看看)$')
TERMINAL = {'complete', 'reused', 'collected', 'empty', 'skipped', 'failed', 'cancelled', 'interrupted'}

def material_in_text(text, topic, fact, url):
    """Conservative receipt evidence; merely naming a work never proves this material was shared."""
    if url and url in text:
        return True
    normalize = lambda s: re.sub('[^\\w\\u4e00-\\u9fff]', '', s).casefold()
    body = normalize(text.replace(topic, ''))
    quote = normalize(fact.replace(topic, ''))
    return bool(len(body) >= 6 and any((quote[i:i + 6] in body for i in range(max(0, len(quote) - 5)))))

class Initiative:

    def __init__(self, db, config, day_plan_edit=None, *, delivery=None, outbound=None, now=None):
        self.db = db
        self.config = config
        self.plans = day_plan_edit
        self.delivery = delivery
        self.outbound = outbound
        setup(db, now)
        self.milestones = Milestones(db, config.get('owner_id', ''), now=now)

    def event(self, key, goal, run, kind, state, note='', at=None):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO initiative_events VALUES(?,?,?,?,?,?,?)', (key, goal, run, kind, state, time.time() if at is None else at, note[:180]))

    def filter(self, rows, at):
        result = []
        for item in rows:
            q = self.db.execute("SELECT * FROM development_questions WHERE id=? AND state='open'", (item.get('question_id'),)).fetchone()
            if not q or q['topic'] != item['topic'] or (not goal_allowed(self.db, q['id'])):
                continue
            with self.db:
                self.db.execute('INSERT OR IGNORE INTO initiative_goals(question_id,domain,content,created,updated) VALUES(?,?,?,?,?)', (q['id'], q['domain'], '沿当前未解问题了解公开资料，可暂时放下', at, at))
            result.append(item)
        return result

    def allowed(self, run):
        if not self.config.get('enabled', True):
            return False
        r = self.db.execute('SELECT g.active,g.domain,q.topic,q.state FROM initiative_actions a JOIN initiative_goals g ON g.id=a.goal_id JOIN development_questions q ON q.id=g.question_id AND q.domain=g.domain WHERE a.run_id=?', (run,)).fetchone()
        return bool(r and r['active'] and (r['state'] == 'open') and public_topic(self.db, r['topic']) and topic_enabled(self.db, r['domain'], r['topic']))

    def selected(self, run, question, at):
        if not question:
            return False
        source = self.db.execute('SELECT d.*,e.state FROM development_decisions d JOIN exploration_runs e ON e.id=d.run_id WHERE d.run_id=? AND d.question_id=?', (run, question['id'])).fetchone()
        if not source or source['state'] != 'running' or (not goal_allowed(self.db, question['id'])):
            return False
        self.filter([{'question_id': question['id'], 'topic': question['topic']}], at)
        goal = self.db.execute('SELECT * FROM initiative_goals WHERE question_id=?', (question['id'],)).fetchone()
        if not goal:
            return False
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO initiative_actions(run_id,goal_id) VALUES(?,?)', (run, goal['id']))
            self.db.execute('UPDATE initiative_goals SET updated=? WHERE id=?', (at, goal['id']))
        if not self.allowed(run):
            return False
        self.event('selected:' + str(run), goal['id'], run, 'selection', 'selected', '原有选择器选中这个问题；不是已经查完', at)
        self.schedule(run, question, at)
        return True

    def schedule(self, run, question, at):
        row = self.db.execute('SELECT * FROM initiative_actions WHERE run_id=?', (run,)).fetchone()
        if not row or row['calendar_state'] != 'not_scheduled':
            return
        if not self.plans or not self.config.get('autonomous_day_plan_enabled', True):
            return
        stamp = datetime.fromtimestamp(at, CAMPUS)
        cutoff = stamp.hour * 60 + stamp.minute
        try:
            domain = question['domain']
            blocks = self.plans.life.plan(domain, stamp)
            plan = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, stamp.date().isoformat())).fetchone()
            if not plan:
                return
            slot = next((b for b in blocks if b['start'] <= cutoff < b['end'] and b['end'] - cutoff >= 5 and (b['kind'] == 'free') and (b['location'] in {'宿舍', '家', '图书馆'}) and GENERIC.fullmatch(b['label'])), None)
            if not slot:
                with self.db:
                    self.db.execute("UPDATE initiative_actions SET calendar_state='not_available',note='没有合适的普通空闲段，未改日程' WHERE run_id=?", (run,))
                return
            manual = self.db.execute("SELECT 1 FROM day_plan_changes WHERE domain=? AND date=? AND start<? AND end>? AND state IN ('saved','verified') AND actor<>'autonomous-exploration'", (domain, stamp.date().isoformat(), slot['end'], max(cutoff, slot['start']))).fetchone()
            if 'console_change_log' in tables(self.db):
                midnight = stamp.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
                for edit in self.db.execute("SELECT before_json,after_json FROM console_change_log WHERE kind='day_plan' AND at>=? ORDER BY at DESC LIMIT 20", (midnight,)):
                    before = json.loads(edit[0]).get('blocks', [])
                    after = json.loads(edit[1]).get('blocks', [])
                    old = next((b for b in before if b['start'] <= cutoff < b['end']), None)
                    new = next((b for b in after if b['start'] <= cutoff < b['end']), None)
                    if old and new and (old != new):
                        manual = True
                        break
            if manual:
                with self.db:
                    self.db.execute("UPDATE initiative_actions SET calendar_state='not_available',note='保留已明确安排的活动' WHERE run_id=?", (run,))
                return
            snap = {'domain': domain, 'date': stamp.date().isoformat(), 'version': fingerprint(dict(plan)), 'session': 'local:exploration:' + domain, 'source_id': 'run:' + str(run), 'actor': 'autonomous-exploration'}
            label = slot['label'] + '，顺便看看' + question['topic'] + '的资料'
            if len(label) > 60 or unsafe_memory(label) or SECRET.search(label):
                return
            with self.db:
                self.db.execute("UPDATE initiative_actions SET calendar_state='pending',original_block=? WHERE run_id=?", (json.dumps(slot, ensure_ascii=False), run))
            self.plans.apply(snap, snap['date'], clock(slot['start']), clock(slot['end']), label, slot['location'], snap['version'], stamp)
            change = self.plans.changes.get(snap['session'], snap['source_id'])
            valid = bool(change and self.plans.changes.verify(change['id']))
            with self.db:
                self.db.execute('UPDATE initiative_actions SET calendar_state=?,change_id=?,note=? WHERE run_id=?', ('verified' if valid else 'unknown', change['id'] if change else '', '已按原日程写入器保存并读回' if valid else '没有核对到当前保存结果', run))
            self.event('calendar:' + str(run), row['goal_id'], run, 'calendar', 'verified' if valid else 'unknown', '日程机会不证明已经阅读', at)
        except Exception as exc:
            with self.db:
                self.db.execute("UPDATE initiative_actions SET calendar_state='failed',note=? WHERE run_id=?", (type(exc).__name__, run))
            self.event('calendar-failed:' + str(run), row['goal_id'], run, 'calendar', 'failed', '日程未确认保存', at)

    def finish(self, run):
        row = self.db.execute('SELECT e.state,e.error,a.goal_id FROM exploration_runs e LEFT JOIN initiative_actions a ON a.run_id=e.id WHERE e.id=?', (run,)).fetchone()
        if not row:
            return
        self.event('result:' + str(run) + ':' + row['state'], row['goal_id'], run, 'execution', row['state'], row['error'])

    def proactive(self, event):
        job = self.outbound.current.get() if self.outbound else None
        session = str(event.unified_msg_origin)
        if not job or job.kind != 'proactive' or job.session != session or (session.rsplit(':', 1)[-1] != str(self.config.get('owner_id', ''))) or (':FriendMessage:' not in session):
            return False
        native = self.db.execute("SELECT state FROM outbound_jobs WHERE id=? AND session=? AND kind='proactive'", (job.ident, session)).fetchone()
        if not native or native[0] not in {'ready', 'waiting', 'submitted'}:
            return False
        from .agent_shared.affect_choices import choose
        last = self.db.execute("SELECT text FROM messages WHERE domain=? AND session=? AND role='user' AND created>? ORDER BY id DESC LIMIT 1", ('qq:' + str(event.get_self_id()), session, time.time() - 2700)).fetchone()
        return not last or choose(last[0], {})['mode'] not in {'support', 'quiet'}

    def sharable(self, domain, session, knowledge):
        if not fact_allowed(self.db, domain, knowledge['id']):
            return False
        return not self.db.execute("SELECT 1 FROM initiative_offers WHERE domain=? AND session=? AND knowledge_id=? AND state IN ('sent','unknown','topic_mentioned') LIMIT 1", (domain, session, knowledge['id'])).fetchone()

    def inject(self, request, domain, query, count):
        if not re.search('查|探索|资料|安排|计划|进展|做了|保存|分享', query):
            return
        snapshot = read_initiative(self.db, domain)
        goals = [g for g in snapshot['goals'] if g['topic'] in query][:1]
        if not goals:
            return
        goal = goals[0]
        action = goal['actions'][0] if goal['actions'] else None
        hint = {'topic': goal['topic'], 'state': goal['label'], 'execution': action['execution_state'] if action else 'not_started', 'saved_facts': action['saved_facts'] if action else 0, 'calendar': action['calendar_state'] if action else 'not_scheduled', 'rule': '安排不等于已做，失败不说成功；分享只认实际回执。不编经历，不必复述本状态。'}
        content = '[agent_initiative]\n' + json.dumps(hint, ensure_ascii=False, separators=(',', ':')) + '\n[/agent_initiative]'
        if count(content) > 180:
            hint = {k: v for k, v in hint.items() if k not in {'calendar', 'rule'}}
            content = '[agent_initiative]\n' + json.dumps(hint, ensure_ascii=False, separators=(',', ':')) + '\n[/agent_initiative]'
        if count(content) <= 180:
            previous = [m for m in list(request.contexts or []) if not (isinstance(m, dict) and str(m.get('content', '')).startswith('[agent_initiative]'))]
            request.contexts = previous + [{'role': 'user', 'content': content}]

    def offer(self, event, knowledge, at):
        domain = 'qq:' + str(event.get_self_id())
        session = str(event.unified_msg_origin)
        actor = str(event.get_sender_id())
        mid = str(event.message_obj.message_id)
        if not session.endswith(':FriendMessage:' + actor) or actor != str(self.config.get('owner_id', '')):
            return False
        proactive = self.proactive(event)
        source = self.db.execute("SELECT id FROM messages WHERE domain=? AND session=? AND sender=? AND message_id=? AND role='user' AND created>? AND created<=?", (domain, session, actor, mid, 0 if proactive else at - 1800, at + 1)).fetchone()
        if not source or not self.sharable(domain, session, knowledge):
            return False
        run = self.db.execute('SELECT max(s.run_id) FROM exploration_saves s JOIN exploration_runs r ON r.id=s.run_id WHERE s.knowledge_id=? AND r.state IN ("complete","reused","collected")', (knowledge['id'],)).fetchone()[0]
        if run is None:
            return False
        goal = self.db.execute('SELECT g.active FROM initiative_actions a JOIN initiative_goals g ON g.id=a.goal_id WHERE a.run_id=?', (run,)).fetchone()
        if goal and (not goal[0]):
            return False
        if not self.delivery:
            return False
        attempt = self.delivery.attempt(event)['id']
        job = self.outbound.current.get() if proactive else None
        key = hashlib.sha256((domain + '|' + session + '|' + attempt + '|' + str(knowledge['id'])).encode()).hexdigest()
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO initiative_offers VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (key, domain, session, source[0], mid, knowledge['id'], run, at, 'offered', '', at, attempt, job.ident if job else ''))
        return key

    def silent(self, event):
        domain = 'qq:' + str(event.get_self_id())
        item = getattr(event, '_agent_delivery_attempt', None) or {}
        if not item.get('id'):
            return
        with self.db:
            self.db.execute("UPDATE initiative_offers SET state='silent',updated=? WHERE domain=? AND session=? AND attempt_id=? AND state='offered'", (time.time(), domain, str(event.unified_msg_origin), item['id']))

    def refresh_shares(self, at):
        rows = self.db.execute("SELECT o.*,k.topic,k.content,k.url FROM initiative_offers o JOIN exploration_knowledge k ON k.id=o.knowledge_id WHERE o.state NOT IN ('sent','withdrawn') ORDER BY o.at DESC LIMIT 60").fetchall()
        for row in rows:
            state = row['state']
            receipt = ''
            if not fact_allowed(self.db, row['domain'], row['knowledge_id']):
                state = 'withdrawn'
            else:
                deliveries = self.db.execute('SELECT text,receipt FROM reply_deliveries WHERE domain=? AND session=? AND attempt_id=? AND at>=? ORDER BY at', (row['domain'], row['session'], row['attempt_id'], row['at'])).fetchall()
                confirmed = next((d for d in deliveries if material_in_text(d['text'], row['topic'], row['content'], row['url'])), None)
                if confirmed:
                    state = 'sent'
                    receipt = confirmed['receipt']
                elif deliveries:
                    state = 'topic_mentioned' if any((row['topic'] in d['text'] for d in deliveries)) else 'not_used'
                else:
                    states = {u[0] for u in self.db.execute('SELECT state FROM reply_send_units WHERE domain=? AND session=? AND attempt_id=? AND created>=?', (row['domain'], row['session'], row['attempt_id'], row['at']))}
                    if states & {'unknown', 'submitted', 'confirmed'}:
                        state = 'unknown'
                    elif states:
                        state = 'failed'
                    elif at - row['at'] > 600 and state == 'offered':
                        state = 'not_used'
            with self.db:
                self.db.execute('UPDATE initiative_offers SET state=?,receipt=?,updated=? WHERE id=?', (state, receipt, at, row['id']))
                if state == 'sent':
                    self.db.execute('INSERT OR IGNORE INTO exploration_shared VALUES(?,?,?,?)', (row['knowledge_id'], row['session'], at, receipt))
                    self.db.execute('UPDATE exploration_share_offers SET sent=?,receipt=? WHERE session=? AND knowledge_id=?', (at, receipt, row['session'], row['knowledge_id']))

    def rollback(self, action, at):
        if not self.plans or action['calendar_state'] not in {'verified', 'pending', 'unknown'}:
            return
        change = self.plans.changes.by_id(action['change_id']) if action['change_id'] else None
        if not change:
            return
        stamp = datetime.fromtimestamp(at, CAMPUS)
        if change['date'] != stamp.date().isoformat() or change['end'] <= stamp.hour * 60 + stamp.minute:
            state = 'historical'
            note = '已过去部分保留，不回写'
        elif not self.plans.changes.verify(change['id']):
            state = 'superseded'
            note = '日程已有其他修改，不覆盖'
        else:
            original = json.loads(action['original_block'])
            plan = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (change['domain'], change['date'])).fetchone()
            slot = next((b for b in json.loads(plan['blocks']) if b['start'] <= change['start'] and b['end'] == change['end'] and (b['label'] == change['label'])), None)
            if not slot:
                return
            snap = {'domain': change['domain'], 'date': change['date'], 'version': fingerprint(dict(plan)), 'session': change['session'], 'source_id': 'rollback:' + str(action['run_id']), 'actor': 'autonomous-exploration'}
            self.plans.apply(snap, snap['date'], clock(slot['start']), clock(slot['end']), original['label'], original['location'], snap['version'], stamp)
            undo = self.plans.changes.get(snap['session'], snap['source_id'])
            valid = bool(undo and self.plans.changes.verify(undo['id']))
            state = 'rolled_back' if valid else 'unknown'
            note = '只撤回当前或未来机会，历史保留' if valid else '撤回结果未确认'
        with self.db:
            self.db.execute('UPDATE initiative_actions SET calendar_state=?,note=? WHERE run_id=?', (state, note, action['run_id']))

    def refresh(self, now=None):
        at = time.time() if now is None else now
        for row in self.db.execute('SELECT a.*,g.active,g.domain FROM initiative_actions a JOIN initiative_goals g ON g.id=a.goal_id ORDER BY a.run_id DESC LIMIT 30').fetchall():
            if row['calendar_state'] in {'pending', 'unknown'}:
                record = self.plans.changes.get('local:exploration:' + row['domain'], 'run:' + str(row['run_id'])) if self.plans else None
                if record:
                    valid = self.plans.changes.verify(record['id'])
                    state = 'verified' if valid else 'superseded' if record['state'] in {'saved', 'verified', 'superseded'} else 'failed'
                else:
                    state = 'failed'
                with self.db:
                    self.db.execute('UPDATE initiative_actions SET calendar_state=?,change_id=?,note=? WHERE run_id=?', (state, record['id'] if record else '', '重启只核对已有写入，不重放修改', row['run_id']))
                row = self.db.execute('SELECT a.*,g.active,g.domain FROM initiative_actions a JOIN initiative_goals g ON g.id=a.goal_id WHERE run_id=?', (row['run_id'],)).fetchone()
            if not row['active']:
                self.rollback(dict(row), at)
            run = self.db.execute('SELECT state FROM exploration_runs WHERE id=?', (row['run_id'],)).fetchone()
            if run and run['state'] in TERMINAL:
                self.finish(row['run_id'])
        self.refresh_shares(at)
        self.milestones.refresh(at)
