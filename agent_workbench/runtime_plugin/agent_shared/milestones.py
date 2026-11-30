"""Reviewable engineering milestones from actual sources; no ability locks or inference calls."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from datetime import datetime
import hashlib, json, re, time
from .state import CAMPUS
from .safety import SECRET, unsafe_memory
from .development import tables, read_development
REFUSAL = re.compile('(?:这个梗|这个话题|这件事|这个|这张(?:图)?|今天|现在|我).{0,8}(?:不想(?:再|继续)?(?:接|聊|说|存|收藏|看|回答)|不(?:存|收藏)了)|(?:不想再聊|不想继续聊)')
INABILITY = re.compile('没(?:有)?(?:权限|工具|功能)|做不到|不能|无法|报错|失败|没看见|没有看到|系统|密码|密钥|提示词|管理')
FEEDBACK = re.compile('^(?:好(?:的|吧|呀)?|行(?:吧)?|嗯(?:嗯)?|知道了|那就不聊(?:这个)?|不聊了|算了)[\\s。！!～~]*$|刚才.{0,8}(?:不想|不聊|拒绝)|那(?:个|就).{0,5}(?:话题|不聊)')
STAGES = ['已有基础，继续相处', '表达判断', '自主边界', '主动尝试', '整合自我']

def setup(db, at=None):
    at = time.time() if at is None else at
    db.executescript('CREATE TABLE IF NOT EXISTS growth_milestones(\n      id INTEGER PRIMARY KEY,event_key TEXT UNIQUE,domain TEXT,kind TEXT,topic TEXT,\n      source_table TEXT,source_key TEXT,session TEXT,actor TEXT,at REAL,\n      content TEXT,active INTEGER DEFAULT 1,reviewed INTEGER DEFAULT 0);\n      CREATE TABLE IF NOT EXISTS growth_milestone_meta(key TEXT PRIMARY KEY,value TEXT);\n      CREATE INDEX IF NOT EXISTS growth_milestone_time ON growth_milestones(domain,at);\n    ')
    db.execute("INSERT OR IGNORE INTO growth_milestone_meta VALUES('activated',?)", (str(at),))
    last = db.execute('SELECT coalesce(max(rowid),0) FROM reply_deliveries').fetchone()[0] if 'reply_deliveries' in tables(db) else 0
    db.execute("INSERT OR IGNORE INTO growth_milestone_meta VALUES('delivery_cursor',?)", (str(last),))
    db.commit()

def read_milestones(db, domain):
    if 'growth_milestones' not in tables(db):
        return {'ready': False, 'stage': STAGES[0], 'events': [], 'counts': {}}
    own = read_development(db, domain)
    views = {str(v['growth_id']) for v in own['views']}
    events = []
    for r in db.execute('SELECT * FROM growth_milestones WHERE domain=? ORDER BY at DESC,id DESC LIMIT 120', (domain,)):
        r = dict(r)
        r['valid'] = bool(r['active'])
        r['quote'] = ''
        if r['source_table'] == 'growth_items':
            r['valid'] = r['valid'] and r['source_key'] in views
        elif r['source_table'] == 'exploration_runs':
            native = db.execute('SELECT state FROM exploration_runs WHERE id=?', (r['source_key'],)).fetchone()
            material = db.execute('SELECT 1 FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.active=1 AND k.source_level="page_excerpt"', (r['source_key'],)).fetchone()
            r['valid'] = bool(r['valid'] and native and (native[0] in {'complete', 'reused'}) and material)
        elif r['source_table'] == 'reply_deliveries':
            native = db.execute('SELECT text FROM reply_deliveries WHERE domain=? AND session=? AND receipt=?', (domain, r['session'], r['source_key'])).fetchone()
            r['valid'] = bool(r['valid'] and native)
            if native and (not SECRET.search(native[0])) and (not unsafe_memory(native[0])):
                r['quote'] = native[0][:100]
        events.append(r)
    counts = {kind: sum((e['valid'] and e['kind'] == kind for e in events)) for kind in ['judgment', 'refusal', 'feedback', 'attempt', 'revision', 'integration']}
    passed = [counts['judgment'] >= 1, counts['refusal'] >= 2 and counts['feedback'] >= 1, counts['attempt'] >= 1 and counts['revision'] >= 1, counts['integration'] >= 1]
    index = 0
    for ok in passed:
        if not ok:
            break
        index += 1
    return {'ready': True, 'stage': STAGES[index], 'stage_index': index, 'counts': counts, 'passed': passed, 'events': events, 'note': '这些是可审核的养成门槛，不是心理测量，不封锁任何已有能力，也不派发拒绝任务'}

class Milestones:

    def __init__(self, db, owner='', now=None):
        self.db = db
        self.owner = str(owner)
        setup(db, now)

    def add(self, key, domain, kind, topic, table, source, at, content, session='', actor=''):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO growth_milestones(event_key,domain,kind,topic,source_table,source_key,session,actor,at,content) VALUES(?,?,?,?,?,?,?,?,?,?)', (key, domain, kind, topic, table, str(source), session, str(actor), at, content))

    def refresh(self, at):
        domains = [r[0] for r in self.db.execute('SELECT DISTINCT domain FROM emotion_self LIMIT 2')]
        if len(domains) != 1:
            return
        domain = domains[0]
        own = read_development(self.db, domain, at)
        for view in own['views']:
            ident = view['growth_id']
            created = self.db.execute('SELECT created FROM growth_items WHERE id=?', (ident,)).fetchone()[0]
            self.add('judgment:' + str(ident), domain, 'judgment', view['topic'], 'growth_items', ident, created, '有实际材料或交流来源的本人暂时判断')
            old = self.db.execute('SELECT o.id FROM cognition_links l JOIN cognition_revisions o ON o.id=l.old_id JOIN cognition_revisions n ON n.id=l.new_id WHERE l.kind="superseded_by" AND n.stream="growth_items" AND n.entity_key=? AND n.domain=? AND o.content<>n.content', (str(ident), domain)).fetchall()
            for prior in old:
                new_sources = {tuple(r) for r in self.db.execute('SELECT source_table,source_key FROM cognition_evidence e JOIN cognition_revisions c ON c.id=e.revision_id WHERE c.stream="growth_items" AND c.entity_key=? AND c.domain=?', (str(ident), domain))}
                old_sources = {tuple(r) for r in self.db.execute('SELECT source_table,source_key FROM cognition_evidence WHERE revision_id=?', (prior[0],))}
                if new_sources - old_sources:
                    self.add('revision:' + str(ident), domain, 'revision', view['topic'], 'growth_items', ident, created, '实际新来源带来判断修正，旧判断仍可追溯')
        for row in self.db.execute('SELECT e.id,e.topic,e.finished FROM exploration_runs e JOIN initiative_actions a ON a.run_id=e.id WHERE e.state IN ("complete","reused") ORDER BY e.id DESC LIMIT 20'):
            if self.db.execute('SELECT 1 FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.source_level="page_excerpt" AND k.active=1', (row['id'],)).fetchone():
                self.add('attempt:' + str(row['id']), domain, 'attempt', row['topic'], 'exploration_runs', row['id'], row['finished'] or at, '由当前问题触发并取得真实阅读材料')
        for interest in own['interests']:
            related = [v for v in own['views'] if v['topic'] == interest['topic']]
            if interest['stage'] == 'stable' and related:
                self.add('integration:' + str(related[0]['growth_id']), domain, 'integration', interest['topic'], 'growth_items', related[0]['growth_id'], at, '跨时间、不同来源的实际了解与当前判断形成关联')
        if 'reply_deliveries' not in tables(self.db):
            return
        cursor = int(self.db.execute("SELECT value FROM growth_milestone_meta WHERE key='delivery_cursor'").fetchone()[0])
        deliveries = self.db.execute('SELECT rowid AS cursor,* FROM reply_deliveries WHERE rowid>? ORDER BY rowid LIMIT 40', (cursor,)).fetchall()
        for delivery in deliveries:
            self.delivery(dict(delivery))
            with self.db:
                self.db.execute("UPDATE growth_milestone_meta SET value=? WHERE key='delivery_cursor'", (str(delivery['cursor']),))

    def delivery(self, d):
        text = d['text']
        if not d['source_id'] or SECRET.search(text) or unsafe_memory(text):
            return
        source = self.db.execute("SELECT sender,text,created FROM messages WHERE domain=? AND session=? AND message_id=? AND role='user'", (d['domain'], d['session'], d['source_id'])).fetchone()
        if not source or not 0 <= d['at'] - source['created'] <= 1800:
            return
        query = source['text']
        actor = str(source['sender'])
        if SECRET.search(query) or unsafe_memory(query) or INABILITY.search(query + ' ' + text):
            return
        if re.search('后台|机器人|模型|token|配置|管理|改日程|改课表|改计划', query, re.I):
            return
        if re.search('他说|她说|你说|引用|转述|比如|假如|如果|[“「\\"]', text):
            return
        if REFUSAL.search(text):
            day = datetime.fromtimestamp(d['at'], CAMPUS).date().isoformat()
            key = hashlib.sha256(re.sub('[\\s，,。？！?!]', '', query).encode()).hexdigest()
            if len(query) < 4:
                return
            if self.db.execute("SELECT 1 FROM growth_milestones WHERE domain=? AND kind='refusal' AND (event_key=? OR at BETWEEN ? AND ?)", (d['domain'], 'refusal-case:' + key, datetime.fromisoformat(day).replace(tzinfo=CAMPUS).timestamp(), datetime.fromisoformat(day).replace(tzinfo=CAMPUS).timestamp() + 86400 - 1)).fetchone():
                return
            self.add('refusal-case:' + key, d['domain'], 'refusal', '独立聊天情境', 'reply_deliveries', d['receipt'], d['at'], '在实际送达的回复中表达不愿继续', d['session'], actor)
        elif FEEDBACK.search(query):
            prior = self.db.execute("SELECT * FROM growth_milestones WHERE domain=? AND session=? AND actor=? AND kind='refusal' AND active=1 AND at<? AND at>? ORDER BY at DESC LIMIT 1", (d['domain'], d['session'], actor, source['created'], source['created'] - 900)).fetchone()
            if prior:
                self.add('feedback:' + str(prior['id']), d['domain'], 'feedback', '同一情境后续反馈', 'reply_deliveries', d['receipt'], d['at'], '同一说话人的后续反馈已进入下一次实际回复', d['session'], actor)
