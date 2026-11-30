"""Canonical links for initiative; native questions, runs, plans and receipts stay authoritative."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import time
from .development import tables, public_topic, topic_enabled, blocked_entities
from .plan_changes import PlanChanges
GOAL_LABELS = {'pending': '还想了解，尚未安排', 'selected': '已选择，正在了解', 'saved': '材料已保存', 'empty': '这次没有新材料', 'skipped': '这次选择静默', 'failed': '本次执行失败', 'unknown': '执行结果未确认', 'cancelled': '本次已停止', 'withdrawn': '已撤回这个方向', 'resolved': '已有对应答案', 'paused': '暂时放下'}
SHARE_LABELS = {'offered': '本轮可选话题，尚未发送', 'sent': '材料已按回执确认分享', 'silent': '本轮静默', 'not_used': '本轮未采用', 'topic_mentioned': '仅提到主题，未确认分享材料', 'failed': '发送失败', 'unknown': '发送结果未确认', 'withdrawn': '候选已撤回'}

def setup(db, at=None):
    at = time.time() if at is None else at
    db.executescript("\n    CREATE TABLE IF NOT EXISTS initiative_meta(key TEXT PRIMARY KEY,value TEXT);\n    CREATE TABLE IF NOT EXISTS initiative_goals(id INTEGER PRIMARY KEY,question_id INTEGER UNIQUE,domain TEXT,content TEXT,active INTEGER DEFAULT 1,reviewed INTEGER DEFAULT 0,created REAL,updated REAL);\n    CREATE TABLE IF NOT EXISTS initiative_actions(run_id INTEGER PRIMARY KEY,goal_id INTEGER,calendar_state TEXT DEFAULT 'not_scheduled',change_id TEXT DEFAULT '',original_block TEXT DEFAULT '',note TEXT DEFAULT '');\n    CREATE TABLE IF NOT EXISTS initiative_offers(id TEXT PRIMARY KEY,domain TEXT,session TEXT,source_id INTEGER,source_mid TEXT,knowledge_id INTEGER,run_id INTEGER,at REAL,state TEXT,receipt TEXT DEFAULT '',updated REAL,attempt_id TEXT DEFAULT '',job_id TEXT DEFAULT '');\n    CREATE INDEX IF NOT EXISTS initiative_offer_source ON initiative_offers(domain,session,source_mid,at);\n    CREATE TABLE IF NOT EXISTS initiative_events(event_key TEXT PRIMARY KEY,goal_id INTEGER,run_id INTEGER,kind TEXT,state TEXT,at REAL,note TEXT);\n    CREATE TRIGGER IF NOT EXISTS initiative_source_delete AFTER DELETE ON messages BEGIN\n      UPDATE initiative_offers SET state='withdrawn' WHERE source_id=OLD.id AND state<>'sent';\n    END;\n    ")
    db.execute("INSERT OR IGNORE INTO initiative_meta VALUES('activated',?)", (str(at),))
    db.commit()

def goal_allowed(db, question_id):
    row = db.execute('SELECT active FROM initiative_goals WHERE question_id=?', (question_id,)).fetchone()
    return not row or bool(row[0])

def fact_allowed(db, domain, ident):
    row = db.execute('SELECT topic,active,source_level FROM exploration_knowledge WHERE id=?', (ident,)).fetchone()
    return bool(row and row['active'] and (row['source_level'] == 'page_excerpt') and public_topic(db, row['topic']) and topic_enabled(db, domain, row['topic']) and (('exploration_knowledge', str(ident)) not in blocked_entities(db, domain)))

def read_initiative(db, domain, now=None):
    at = time.time() if now is None else now
    if 'initiative_goals' not in tables(db):
        return {'ready': False, 'goals': [], 'offers': [], 'events': [], 'metrics': {}}
    goals = []
    for r in db.execute('SELECT g.*,q.topic,q.question,q.angle,q.state question_state,q.reason question_reason FROM initiative_goals g JOIN development_questions q ON q.id=g.question_id AND q.domain=g.domain WHERE g.domain=? ORDER BY g.updated DESC,g.id DESC LIMIT 40', (domain,)):
        r = dict(r)
        actions = []
        for a in db.execute('SELECT a.*,e.state execution_state,e.error,e.started,e.finished,e.calls,e.input_bound,e.output_bound FROM initiative_actions a JOIN exploration_runs e ON e.id=a.run_id WHERE a.goal_id=? ORDER BY e.id DESC LIMIT 6', (r['id'],)):
            a = dict(a)
            a.pop('original_block', None)
            a['saved_facts'] = db.execute('SELECT count(*) FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.active=1', (a['run_id'],)).fetchone()[0]
            a['saved_images'] = db.execute("SELECT count(*) FROM exploration_images WHERE run_id=? AND status='saved' AND active=1", (a['run_id'],)).fetchone()[0] if 'exploration_images' in tables(db) else 0
            a['calendar_current'] = False
            if a['change_id']:
                change = db.execute('SELECT * FROM day_plan_changes WHERE id=?', (a['change_id'],)).fetchone()
                a['calendar_current'] = bool(change and a['calendar_state'] == 'verified' and PlanChanges.matches(db, dict(change)))
            actions.append(a)
        r['actions'] = actions
        latest = actions[0] if actions else None
        state = 'pending'
        if not r['active'] or not topic_enabled(db, domain, r['topic']):
            state = 'withdrawn'
        elif r['question_state'] == 'resolved':
            state = 'resolved'
        elif r['question_state'] in {'paused', 'withdrawn'}:
            state = r['question_state']
        elif latest:
            native = latest['execution_state']
            state = 'selected' if native == 'running' else 'saved' if native in {'complete', 'reused', 'collected'} else native if native in GOAL_LABELS else 'unknown'
        r['state'] = state
        r['label'] = GOAL_LABELS.get(state, state)
        goals.append(r)
    offers = []
    for row in db.execute('SELECT o.*,k.topic,k.url,k.title FROM initiative_offers o JOIN exploration_knowledge k ON k.id=o.knowledge_id WHERE o.domain=? ORDER BY o.at DESC LIMIT 30', (domain,)):
        r = dict(row)
        r['label'] = SHARE_LABELS.get(r['state'], r['state'])
        offers.append(r)
    events = [dict(r) for r in db.execute('SELECT * FROM initiative_events ORDER BY at DESC,rowid DESC LIMIT 30')]
    recent = db.execute('SELECT count(*),coalesce(sum(calls),0),coalesce(sum(input_bound),0),coalesce(sum(output_bound),0),sum(state="skipped"),sum(state IN ("failed","cancelled","interrupted")) FROM exploration_runs WHERE started>?', (at - 86400,)).fetchone()
    metrics = {'window_hours': 24, 'runs': recent[0], 'calls': recent[1], 'input_bound': recent[2], 'output_bound': recent[3], 'silent_choices': recent[4] or 0, 'unsuccessful_runs': recent[5] or 0, 'new_facts': db.execute('SELECT count(*) FROM exploration_saves s JOIN exploration_runs e ON e.id=s.run_id WHERE e.started>? AND s.is_new=1', (at - 86400,)).fetchone()[0], 'confirmed_shares': db.execute("SELECT count(*) FROM initiative_offers WHERE domain=? AND at>? AND state='sent'", (domain, at - 86400)).fetchone()[0], 'new_model_calls': 0, 'limits': {'daily_runs': 4, 'cooldown_seconds': 10800, 'select_input': 1500, 'plan_input': 4000, 'learn_input': 9000, 'select_output': 200, 'plan_output': 500, 'learn_output': 1200, 'daily_research_budget_cny': 1, 'max_research_steps': 3}}
    commitments = []
    if 'character_commitments' in tables(db):
        commitments = [dict(r) for r in db.execute("SELECT id,label,due_date,state,memory_id,source_receipt FROM character_commitments c WHERE domain=? AND state IN ('recorded','scheduled','needs_time') AND (memory_id IS NULL OR EXISTS(SELECT 1 FROM memories m WHERE m.id=c.memory_id AND m.active=1)) ORDER BY due_date LIMIT 8", (domain,))]
    metrics['daily'] = [dict(r) for r in db.execute('SELECT day,count(*) runs,coalesce(sum(calls),0) calls,coalesce(sum(input_bound),0) input_bound,coalesce(sum(output_bound),0) output_bound,sum(state="skipped") silent_choices,sum(state IN ("failed","cancelled","interrupted")) unsuccessful_runs FROM exploration_runs GROUP BY day ORDER BY day DESC LIMIT 7')]
    baseline = db.execute("SELECT value FROM initiative_meta WHERE key='baseline_metrics'").fetchone()
    return {'ready': True, 'goals': goals, 'offers': offers, 'events': events, 'metrics': metrics, 'baseline': json.loads(baseline[0]) if baseline else None, 'commitments': commitments}
