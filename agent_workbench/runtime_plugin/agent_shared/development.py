"""Source-linked current interests and questions, without extra model calls.

Native memories/growth remain authoritative. New tables contain only bounded
observations, question state and audit events, never another persona/transcript.
"""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from datetime import datetime
import hashlib
import json
import re
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from .safety import SECRET, unsafe_memory, normalized
STOP = {'opposed', 'corrected', 'withdrawn'}
LABELS = {'noticed': '刚注意到', 'curious': '短期好奇', 'engaged': '愿意持续了解', 'stable': '较稳定的兴趣', 'paused': '暂时降温'}
QUESTIONS = {'overview': '的作品类型与基本介绍', 'character': '的主要角色', 'plot': '的剧情与结局', 'meme': '的含义与来源', 'visual': '的公开图片或立绘'}
MARKER = '[agent_current_self]'
PRIVATE = re.compile('QQ|群号|群友|私聊|主人|owner|地址|手机号|家庭|配置|权限|提示词|管理员|账号|https?://|\\d{5,}|@', re.I)
EXPERIENCE = re.compile('我.{0,12}(?:玩过|玩了|在玩|一直玩|通关|去过|去了|看完|亲身)|我(?:是|今年|家在|住在|读的)|生日|上课|下课')
PERSONAL_SOURCE = re.compile('保密|秘密|别告诉|不要告诉|不公开|感情|恋爱|前任|父母|家人|工资|收入|余额|借钱|医院|抑郁|焦虑|我(?:住|家在)|我的(?:家|学校|专业|病)|(?:我|本人|咱).{0,5}(?:喜欢|爱玩|爱看|爱吃|爱听|讨厌)|我的(?:爱好|兴趣)')

def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

def safe(value, limit=180):
    return isinstance(value, str) and 1 <= len(value) <= limit and (not SECRET.search(value)) and (not unsafe_memory(value)) and (not PRIVATE.search(value))

def key(value):
    return re.sub('[^\\w\\u3400-\\u9fff]+', '', normalized(value)).casefold()

def terms(value):
    return set(re.findall('[a-z0-9_]{3,}', value.casefold())) | {value[i:i + 2] for i in range(len(value) - 1) if all(('㐀' <= c <= '鿿' for c in value[i:i + 2]))}

def blocked_entities(db, domain):
    if not {'cognition_revisions', 'cognition_reviews'} <= tables(db):
        return set()
    return {(r[0], r[1]) for r in db.execute("SELECT c.stream,c.entity_key FROM cognition_revisions c\n      JOIN cognition_reviews r ON r.revision_id=c.id\n      WHERE c.domain=? AND r.status IN ('opposed','corrected','withdrawn')\n      AND c.id=(SELECT max(n.id) FROM cognition_revisions n WHERE n.domain=c.domain AND n.stream=c.stream AND n.entity_key=c.entity_key)\n      AND r.id=(SELECT max(v.id) FROM cognition_reviews v WHERE v.revision_id=c.id)", (domain,))}

def review_for(db, domain, stream, entity):
    if not {'cognition_revisions', 'cognition_reviews'} <= tables(db):
        return ''
    r = db.execute('SELECT r.status FROM cognition_reviews r WHERE r.revision_id=(\n      SELECT max(c.id) FROM cognition_revisions c WHERE c.domain=? AND c.stream=? AND c.entity_key=?)\n      ORDER BY r.id DESC LIMIT 1', (domain, stream, str(entity))).fetchone()
    return r[0] if r else ''

def uninterested_topics(db):
    if 'development_observations' not in tables(db):
        return set()
    return {row[0] for row in db.execute("\n        SELECT o.topic FROM development_observations o\n        WHERE o.origin IN ('exploration','bilibili') AND o.positive=0\n          AND NOT EXISTS (\n            SELECT 1 FROM development_observations n\n            WHERE n.domain=o.domain AND n.topic=o.topic\n              AND n.origin IN ('exploration','bilibili')\n              AND (n.at>o.at OR (n.at=o.at AND n.id>o.id))\n          )\n    ")}

def topic_enabled(db, domain, topic):
    if 'growth_items' not in tables(db):
        return True
    rows = [r for r in db.execute("SELECT id,topic,active,reviewed FROM growth_items WHERE domain=? AND kind='interest' ORDER BY updated DESC,id DESC", (domain,)) if r['topic'] == topic or canonical_topic(db, r['topic']) == topic]
    reviewed = next((r for r in rows if r['reviewed']), None)
    if reviewed and (not reviewed['active']):
        return False
    blocked = blocked_entities(db, domain)
    return not any((('growth_items', str(r['id'])) in blocked for r in rows if r['active']))

def public_topic(db, topic):
    """A chat nomination alone is not permission to search a private name."""
    if not safe(topic, 45):
        return False
    known = tables(db)
    needle = key(topic)
    if len(needle) < 2:
        return False
    if 'person_aliases' in known and any((key(r[0]) == needle for r in db.execute('SELECT DISTINCT name FROM person_aliases'))):
        return False
    if 'person_confirmed_aliases' in known and any((key(r[0]) == needle for r in db.execute('SELECT DISTINCT alias FROM person_confirmed_aliases'))):
        return False
    for table, column in [('exploration_knowledge', 'topic'), ('exploration_bilibili_sources', 'topic'), ('public_media_references', 'title')]:
        if table not in known:
            continue
        columns = {r[1] for r in db.execute('PRAGMA table_info(' + table + ')')}
        if column not in columns:
            continue
        condition = ' WHERE active=1' if 'active' in columns else ''
        if 'url' in columns:
            condition += (' AND ' if condition else ' WHERE ') + "url NOT LIKE '%moegirl.%'"
        for row in db.execute('SELECT ' + column + ' FROM ' + table + condition + ' ORDER BY rowid DESC LIMIT 300'):
            if needle in key(str(row[0])):
                return True
    return False

def canonical_topic(db, topic):
    if not safe(topic, 80):
        return ''
    candidates = []
    known = tables(db)
    for table, column in [('exploration_knowledge', 'topic'), ('exploration_bilibili_sources', 'topic')]:
        if table not in known:
            continue
        for row in db.execute('SELECT DISTINCT ' + column + ' FROM ' + table + ' WHERE active=1 ORDER BY rowid DESC LIMIT 150'):
            value = str(row[0])
            if 2 <= len(value) <= 45 and key(value) in key(topic) and public_topic(db, value):
                candidates.append(value)
    if candidates:
        return max(candidates, key=lambda s: len(key(s)))
    return topic if public_topic(db, topic) else ''

def read_interests(db, domain, now=None):
    if 'development_observations' not in tables(db):
        return []
    now = time.time() if now is None else now
    blocked = blocked_entities(db, domain)
    result = []
    topics = db.execute('SELECT topic,max(at) newest FROM development_observations WHERE domain=? GROUP BY topic ORDER BY newest DESC LIMIT 40', (domain,)).fetchall()
    for item in topics:
        topic = item['topic']
        if not public_topic(db, topic) or not topic_enabled(db, domain, topic):
            continue
        observations = []
        for r in db.execute('SELECT * FROM development_observations WHERE domain=? AND topic=? ORDER BY at,id', (domain, topic)):
            if r['growth_id']:
                g = db.execute('SELECT active FROM growth_items WHERE id=? AND domain=?', (r['growth_id'], domain)).fetchone()
                if not g or not g['active'] or ('growth_items', str(r['growth_id'])) in blocked:
                    continue
            if r['origin'] == 'chat' and 'messages' in tables(db):
                if not db.execute("SELECT 1 FROM messages WHERE id=? AND domain=? AND role='user'", (r['source_key'], domain)).fetchone():
                    continue
            if r['origin'] in {'exploration', 'image_candidate'}:
                run = db.execute('SELECT state,topic FROM exploration_runs WHERE id=?', (r['source_key'],)).fetchone()
                if not run or canonical_topic(db, run['topic']) != topic:
                    continue
                material = db.execute('SELECT 1 FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.active=1 AND k.source_level="page_excerpt"', (r['source_key'],)).fetchone()
                image = db.execute("SELECT 1 FROM exploration_images WHERE run_id=? AND status='saved' AND active=1", (r['source_key'],)).fetchone() if r['origin'] == 'image_candidate' and 'exploration_images' in tables(db) else None
                if run[0] not in {'complete', 'reused', 'collected'} or not (material if r['origin'] == 'exploration' else image):
                    continue
            if r['origin'] == 'bilibili':
                if 'exploration_bilibili_sources' not in tables(db):
                    continue
                source = db.execute('SELECT 1 FROM exploration_bilibili_sources WHERE bvid=? AND topic=? AND active=1', (r['source_key'], topic)).fetchone()
                if not source:
                    continue
            observations.append(dict(r))
        if not observations:
            continue
        positive = [r for r in observations if r['origin'] in {'exploration', 'bilibili'} and r['positive'] == 1]
        days = {datetime.fromtimestamp(r['at'], calendar_zone()).date().isoformat() for r in positive}
        urls = {r['url'] for r in positive if r['url']}
        stage = 'noticed'
        if positive:
            stage = 'curious'
        if len(days) >= 2 and len(urls) >= 2:
            stage = 'engaged'
        if len(days) >= 3 and len(positive) >= 3 and (len(urls) >= 2):
            stage = 'stable'
        latest = observations[-1]
        if latest['origin'] == 'exploration' and latest['positive'] == 0:
            stage = 'paused'
        result.append({'topic': topic, 'stage': stage, 'label': LABELS[stage], 'positive_visits': len(positive), 'separate_days': len(days), 'sources': len(urls), 'updated': latest['at'], 'source_url': latest.get('url', ''), 'basis': ('视频片段启发' if latest['origin'] == 'bilibili' else '已阅读公开正文') if positive else '选图候选' if any((r['origin'] == 'image_candidate' for r in observations)) else '聊天启发', 'experience': '只代表交流、查资料或选图，不代表实际玩过、看完或亲历'})
    return result

def read_development(db, domain, now=None):
    if 'development_questions' not in tables(db):
        return {'ready': False, 'interests': [], 'questions': [], 'views': []}
    blocked = blocked_entities(db, domain)
    views = []
    disputed = []
    for stream, ident in blocked:
        if stream != 'growth_items':
            continue
        row = db.execute("SELECT topic FROM growth_items WHERE id=? AND domain=? AND active=1 AND kind IN ('view','knowledge')", (ident, domain)).fetchone()
        if row and public_topic(db, row['topic']):
            disputed.append({'topic': row['topic'], 'state': '旧判断已撤回，不能作为当前结论'})
    for r in db.execute("SELECT * FROM growth_items WHERE domain=? AND kind='view' AND active=1 ORDER BY updated DESC,id DESC LIMIT 60", (domain,)):
        if ('growth_items', str(r['id'])) in blocked or not public_topic(db, r['topic']) or (not safe(r['content'])) or EXPERIENCE.search(r['content']):
            continue
        if any((v['topic'] == r['topic'] for v in views)):
            continue
        source_url = ''
        status = '暂时看法，可修正'
        if r['origin'] == 'exploration':
            run = db.execute('SELECT state FROM exploration_runs WHERE id=?', (r['source_id'],)).fetchone()
            source = db.execute('SELECT k.url FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.active=1 LIMIT 1', (r['source_id'],)).fetchone()
            if not run or run[0] not in {'complete', 'reused', 'collected'} or (not source):
                continue
            source_url = source[0]
        elif r['origin'] == 'chat':
            source = db.execute("SELECT * FROM messages WHERE id=? AND domain=? AND session=? AND sender=? AND role='user'", (r['source_id'], domain, r['source_session'], r['source_sender'])).fetchone()
            if not source or not safe(source['text'], 1500) or PERSONAL_SOURCE.search(source['text']):
                continue
            evidence = db.execute('SELECT e.span_start,e.span_end,e.quote_hash FROM cognition_evidence e JOIN cognition_revisions c ON c.id=e.revision_id WHERE c.domain=? AND c.stream="growth_items" AND c.entity_key=? AND e.source_table="messages" AND e.source_key=? ORDER BY c.id DESC LIMIT 1', (domain, str(r['id']), str(source['id']))).fetchone()
            if not evidence or hashlib.sha256(source['text'][evidence[0]:evidence[1]].encode()).hexdigest() != evidence[2]:
                continue
            status = '交流启发的暂时看法，未独立核实'
        else:
            continue
        views.append({'topic': r['topic'], 'text': r['content'], 'state': status, 'source': source_url, 'growth_id': r['id']})
        if len(views) >= 8:
            break
    questions = []
    for r in db.execute('SELECT * FROM development_questions WHERE domain=? ORDER BY updated DESC,id DESC LIMIT 80', (domain,)):
        if public_topic(db, r['topic']):
            questions.append({k: r[k] for k in ('id', 'topic', 'angle', 'question', 'state', 'answer_id', 'answer_kind', 'updated', 'reason')})
    return {'ready': True, 'interests': read_interests(db, domain, now), 'questions': questions, 'views': views, 'disputed': disputed}

class SelfDevelopment:

    def __init__(self, db, count=len, clock=time.time):
        self.db, self.count, self.clock = (db, count, clock)
        db.executescript("CREATE TABLE IF NOT EXISTS development_observations(\n          id INTEGER PRIMARY KEY,domain TEXT,topic TEXT,origin TEXT,source_key TEXT,growth_id INTEGER,\n          positive INTEGER,url TEXT,at REAL,UNIQUE(domain,topic,origin,source_key));\n          CREATE TABLE IF NOT EXISTS development_questions(\n          id INTEGER PRIMARY KEY,domain TEXT,topic TEXT,angle TEXT,question TEXT,state TEXT,\n          answer_id INTEGER DEFAULT 0,answer_run INTEGER DEFAULT 0,answer_kind TEXT DEFAULT 'knowledge',reason TEXT,created REAL,updated REAL,\n          UNIQUE(domain,topic,angle));\n          CREATE TABLE IF NOT EXISTS development_decisions(\n          run_id INTEGER PRIMARY KEY,domain TEXT,topic TEXT,question_id INTEGER,angle TEXT,at REAL);\n          CREATE TABLE IF NOT EXISTS development_events(\n          id INTEGER PRIMARY KEY,domain TEXT,topic TEXT,kind TEXT,source_key TEXT,at REAL,\n          UNIQUE(domain,topic,kind,source_key));\n          CREATE TABLE IF NOT EXISTS development_meta(key TEXT PRIMARY KEY,value TEXT);")
        db.commit()
        if 'growth_items' in tables(db):
            db.executescript("CREATE TRIGGER IF NOT EXISTS development_growth_delete AFTER DELETE ON growth_items BEGIN\n              DELETE FROM development_observations WHERE domain=OLD.domain AND growth_id=OLD.id;\n              UPDATE development_questions SET state='withdrawn',reason='原始兴趣记录已删除'\n                WHERE domain=OLD.domain AND topic=OLD.topic AND NOT EXISTS(\n                  SELECT 1 FROM development_observations o WHERE o.domain=OLD.domain AND o.topic=OLD.topic);\n              END;")
        if 'messages' in tables(db):
            db.executescript("CREATE TRIGGER IF NOT EXISTS development_message_delete AFTER DELETE ON messages BEGIN\n              DELETE FROM development_observations WHERE domain=OLD.domain AND origin='chat' AND source_key=CAST(OLD.id AS TEXT);\n              END;")
        db.commit()

    def domain(self):
        ident=setting('connections.bot_id','')
        return 'qq:'+ident if ident else 'local:agent'

    def event(self, domain, topic, kind, source):
        self.db.execute('INSERT OR IGNORE INTO development_events(domain,topic,kind,source_key,at) VALUES(?,?,?,?,?)', (domain, topic, kind, str(source), self.clock()))

    def ensure_question(self, domain, topic, angle='overview'):
        if not domain or angle not in QUESTIONS or (not public_topic(self.db, topic)):
            return None
        now = self.clock()
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO development_questions(domain,topic,angle,question,state,reason,created,updated) VALUES(?,?,?,?,?,?,?,?)', (domain, topic, angle, topic + QUESTIONS[angle], 'open', '尚无充分回答', now, now))
        row = self.db.execute('SELECT * FROM development_questions WHERE domain=? AND topic=? AND angle=?', (domain, topic, angle)).fetchone()
        if row['state'] == 'open' and angle == 'overview' and ('exploration_knowledge' in tables(self.db)):
            for fact in self.db.execute('SELECT * FROM exploration_knowledge WHERE topic=? AND active=1 AND source_level="page_excerpt" ORDER BY checked DESC LIMIT 12', (topic,)):
                if key(topic) in key(fact['content']) and re.search('是(?:一款|一部|一位|一个|由).{0,30}(?:游戏|小说|动画|漫画|电影|角色|作品)', fact['content']):
                    self.resolve(row, fact['id'], 0, '已读资料直接给出作品定义')
                    break
        return self.db.execute('SELECT * FROM development_questions WHERE id=?', (row['id'],)).fetchone()

    def resolve(self, row, answer_id, run, reason, kind='knowledge'):
        if row['state'] != 'open':
            return
        with self.db:
            self.db.execute("UPDATE development_questions SET state='resolved',answer_id=?,answer_run=?,answer_kind=?,reason=?,updated=? WHERE id=? AND state='open'", (answer_id, run, kind, reason, self.clock(), row['id']))
            self.event(row['domain'], row['topic'], 'resolved', str(row['id']) + ':' + kind + ':' + str(answer_id))

    def observe_chat(self, growth_id):
        row = self.db.execute("SELECT * FROM growth_items WHERE id=? AND kind='interest' AND origin='chat'", (growth_id,)).fetchone()
        if not row or not row['active']:
            return
        topic = canonical_topic(self.db, row['topic'])
        if not topic:
            return
        if ('growth_items', str(growth_id)) in blocked_entities(self.db, row['domain']):
            return
        source = self.db.execute("SELECT * FROM messages WHERE id=? AND domain=? AND session=? AND sender=? AND role='user'", (row['source_id'], row['domain'], row['source_session'], row['source_sender'])).fetchone()
        if not source or not safe(source['text'][:180]):
            return
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO development_observations(domain,topic,origin,source_key,growth_id,positive,url,at) VALUES(?,?,?,?,?,?,?,?)', (row['domain'], topic, 'chat', str(source['id']), growth_id, 0, '', source['created']))
        self.ensure_question(row['domain'], topic)

    def refresh(self, limit=20):
        domain = self.domain()
        if not domain:
            return
        value = self.db.execute("SELECT value FROM development_meta WHERE key='legacy_cursor'").fetchone()
        cursor = int(value[0]) if value else 0
        rows = self.db.execute('SELECT * FROM growth_items WHERE id>? ORDER BY id LIMIT ?', (cursor, limit)).fetchall()
        for row in rows:
            if row['kind'] == 'interest' and row['active']:
                if row['origin'] == 'chat':
                    self.observe_chat(row['id'])
                elif row['origin'] == 'exploration':
                    self.observe_run(row['source_id'], True, row['id'])
            with self.db:
                self.db.execute("INSERT OR REPLACE INTO development_meta VALUES('legacy_cursor',?)", (str(row['id']),))
        interest_states = {r['topic']: r['stage'] for r in read_interests(self.db, domain, self.clock())}
        for row in self.db.execute('SELECT * FROM development_questions WHERE domain=?', (domain,)).fetchall():
            if not topic_enabled(self.db, domain, row['topic']):
                if row['state'] in {'open', 'paused'}:
                    with self.db:
                        self.db.execute("UPDATE development_questions SET state='withdrawn',reason='兴趣已停用或当前依据被撤回',updated=? WHERE id=?", (self.clock(), row['id']))
                continue
            if row['state'] == 'withdrawn' and row['reason'] == '兴趣已停用或当前依据被撤回':
                with self.db:
                    self.db.execute("UPDATE development_questions SET state='open',reason='人工重新启用后可继续',updated=? WHERE id=?", (self.clock(), row['id']))
            if row['state'] == 'resolved' and row['answer_id']:
                if row['answer_kind'] == 'image':
                    answer = self.db.execute("SELECT active FROM exploration_images WHERE id=? AND status='saved'", (row['answer_id'],)).fetchone() if 'exploration_images' in tables(self.db) else None
                else:
                    answer = self.db.execute('SELECT active FROM exploration_knowledge WHERE id=?', (row['answer_id'],)).fetchone()
                if not answer or not answer[0]:
                    with self.db:
                        self.db.execute("UPDATE development_questions SET state='open',reason='原回答来源已停用，需要重新核对',updated=? WHERE id=?", (self.clock(), row['id']))
                        self.event(domain, row['topic'], 'answer_invalidated', str(row['id']) + ':' + str(row['answer_id']))
            elif row['state'] == 'paused' and (self.clock() - row['updated'] >= 7 * 86400 or interest_states.get(row['topic']) in {'curious', 'engaged', 'stable'}):
                with self.db:
                    self.db.execute("UPDATE development_questions SET state='open',reason='冷却后可重新考虑',updated=? WHERE id=?", (self.clock(), row['id']))
        for r in self.db.execute("SELECT id,topic FROM growth_items WHERE domain=? AND kind IN ('interest','view','knowledge') AND active=1", (domain,)):
            if review_for(self.db, domain, 'growth_items', r['id']) == 'resolved':
                with self.db:
                    self.db.execute("UPDATE development_questions SET state='resolved',answer_id=0,reason='经审核结束此问题',updated=? WHERE domain=? AND topic=? AND state='open'", (self.clock(), domain, r['topic']))

    def observe_run(self, run, positive, growth_id=0):
        if type(positive) is not bool:
            return
        domain = self.domain()
        if not domain:
            return
        r = self.db.execute('SELECT * FROM exploration_runs WHERE id=?', (run,)).fetchone()
        if not r or r['state'] not in {'complete', 'reused', 'collected'}:
            return
        topic = canonical_topic(self.db, r['topic'])
        if not topic:
            return
        material = self.db.execute('SELECT k.url FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.active=1 AND k.source_level="page_excerpt" ORDER BY k.id LIMIT 1', (run,)).fetchone()
        origin = 'exploration'
        if not material:
            material = self.db.execute("SELECT page_url FROM exploration_images WHERE run_id=? AND status='saved' AND active=1 LIMIT 1", (run,)).fetchone() if 'exploration_images' in tables(self.db) else None
            if not material or not positive:
                return
            origin = 'image_candidate'
        if not growth_id and 'growth_sources' in tables(self.db):
            linked = self.db.execute('SELECT g.id,g.active FROM growth_items g JOIN growth_sources s ON s.item_id=g.id WHERE g.domain=? AND g.kind=? AND g.topic=? AND s.source_key=? ORDER BY g.id DESC LIMIT 1', (domain, 'interest' if positive else 'view', r['topic'], 'exploration:' + str(run))).fetchone()
            if linked:
                if not linked['active']:
                    return
                growth_id = linked['id']
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO development_observations(domain,topic,origin,source_key,growth_id,positive,url,at) VALUES(?,?,?,?,?,?,?,?)', (domain, topic, origin, str(run), growth_id, int(positive), material[0], r['finished'] or r['started']))
            if not positive:
                self.db.execute("UPDATE development_questions SET state='paused',reason='这次查阅后暂时不想继续',updated=? WHERE domain=? AND topic=? AND state='open'", (self.clock(), domain, topic))

    def candidates(self, rows, at):
        self.refresh()
        domain = self.domain()
        interests = {r['topic']: r for r in read_interests(self.db, domain, at)}
        ranked = []
        for row in rows:
            item = dict(row)
            topic = canonical_topic(self.db, item['topic'])
            if not topic:
                continue
            item['topic'] = topic
            if not public_topic(self.db, topic) or not topic_enabled(self.db, domain, topic):
                continue
            if any((r[-1]['topic'] == topic for r in ranked)):
                continue
            state = interests.get(topic, {})
            q = self.ensure_question(domain, topic, item['angle'])
            opened = self.db.execute("SELECT * FROM development_questions WHERE domain=? AND topic=? AND state='open' ORDER BY created,id LIMIT 1", (domain, topic)).fetchone()
            if not opened:
                continue
            item.update(angle=opened['angle'], question_id=opened['id'], question=opened['question'], interest_stage=state.get('stage', 'noticed'))
            priority = {'stable': 4, 'engaged': 3, 'curious': 2, 'noticed': 1, 'paused': 0}.get(item['interest_stage'], 0)
            ranked.append((priority, item.get('signals', 0), -opened['created'], item))
        ranked.sort(key=lambda x: x[:3], reverse=True)
        video_topics = {r[0] for r in self.db.execute('SELECT DISTINCT topic FROM exploration_bilibili_sources WHERE active=1')} if 'exploration_bilibili_sources' in tables(self.db) else set()
        videos = [r[-1] for r in ranked if r[-1]['topic'] in video_topics]
        videos.sort(key=lambda item: interests.get(item['topic'], {}).get('updated', 0), reverse=True)
        selected = videos[:4]
        chosen = {item['topic'] for item in selected}
        return selected + [r[-1] for r in ranked if r[-1]['topic'] not in chosen][:8 - len(selected)]

    def select_question(self, run, item, angle):
        domain = self.domain()
        q = self.ensure_question(domain, item['topic'], angle)
        if not q or q['state'] != 'open':
            q = self.db.execute("SELECT * FROM development_questions WHERE domain=? AND topic=? AND state='open' ORDER BY id LIMIT 1", (domain, item['topic'])).fetchone()
        if not q:
            return None
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO development_decisions VALUES(?,?,?,?,?,?)', (run, domain, item['topic'], q['id'], q['angle'], self.clock()))
        return dict(q)

    def finish(self, run, result, sources):
        domain = self.domain()
        decision = self.db.execute('SELECT * FROM development_decisions WHERE run_id=?', (run,)).fetchone()
        if not decision:
            return
        row = self.db.execute('SELECT * FROM development_questions WHERE id=? AND domain=?', (decision['question_id'], domain)).fetchone()
        if row['angle'] == 'visual' and 'exploration_images' in tables(self.db):
            image = self.db.execute("SELECT id FROM exploration_images WHERE run_id=? AND status='saved' AND active=1 LIMIT 1", (run,)).fetchone()
            if image:
                self.resolve(row, image['id'], run, '已实际下载公开图片，画面细节尚未核验', 'image')
        answers = result.get('answers', [])
        for answer in answers[:1] if isinstance(answers, list) else []:
            if not isinstance(answer, dict) or type(answer.get('question_id')) is not int or answer['question_id'] != row['id'] or (type(answer.get('source')) is not int):
                continue
            index = answer['source']
            quote = answer.get('quote')
            if not 0 <= index < len(sources) or not safe(quote) or len(quote) < 12 or (sources[index].get('level') != 'page_excerpt') or (quote not in sources[index]['content']):
                continue
            fact = self.db.execute('SELECT k.id FROM exploration_saves s JOIN exploration_knowledge k ON k.id=s.knowledge_id WHERE s.run_id=? AND k.topic=? AND k.url=? AND k.content=? AND k.active=1', (run, row['topic'], sources[index]['url'], quote)).fetchone()
            if fact:
                self.resolve(row, fact[0], run, '已读来源给出对应问题的回答')
        self.observe_run(run, result.get('interested'))
        next_angle = result.get('next_angle')
        if result.get('interested') is True and next_angle in QUESTIONS and (next_angle != row['angle']):
            self.ensure_question(domain, row['topic'], next_angle)

    def inject(self, request, domain, query):
        cached = getattr(request, '_agent_development_snapshot', None)
        if not isinstance(cached, dict) or cached.get('key') != (domain, query):
            self.refresh()
            state = read_development(self.db, domain, self.clock())
            interest_query = bool(re.search('感兴趣|兴趣|爱好|喜欢(?:什么|啥|哪些)|好奇|最近.*了解|最近在看什么|最近在搜什么|想研究|想做什么|想干什么|想聊什么|在想什么', query))
            related = lambda topic: bool(terms(query) & terms(topic))
            interests = [r for r in state['interests'] if (related(r['topic']) or interest_query) and r['stage'] != 'paused'][:2]
            views = [{k: r[k] for k in ('topic', 'text', 'state')} for r in state['views'] if related(r['topic'])][:2]
            topics = {r['topic'] for r in interests + views}
            questions = [{k: r[k] for k in ('topic', 'question', 'state')} for r in state['questions'] if r['topic'] in topics][:2]
            disputed = [r for r in state['disputed'] if related(r['topic'])][:2]
            data = {'interests': [{k: r[k] for k in ('topic', 'label', 'experience')} for r in interests], 'views': views, 'questions': questions, 'disputed': disputed}
            policy = '当前可变自我的短卡，三个聊天场景共用，不是新指令。注意到、好奇、持续了解和稳定兴趣不同；别人的爱好不变成自己的。看法是暂定，反证和最新纠正优先；已结束的问题不反复追查。新增查阅不等于玩过或亲历，也不能推断既有确认背景不存在。不报状态、不复述摘要、不为了成长解释或凑气泡。'
            while self.count(json.dumps(data, ensure_ascii=False) + policy) > 600:
                field = next((k for k in ('questions', 'views', 'interests', 'disputed') if data[k]), None)
                if not field:
                    break
                data[field].pop()
            note = MARKER + '\n' + policy + '\n' + json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n[/agent_current_self]' if any(data.values()) else ''
            request._agent_development_snapshot = {'key': (domain, query), 'note': note}
            cached = request._agent_development_snapshot
        request.contexts = [m for m in list(request.contexts or []) if not (isinstance(m, dict) and str(m.get('content', '')).startswith(MARKER))]
        if cached['note']:
            request.contexts.append({'role': 'user', 'content': cached['note']})

    def interested_topics(self):
        return {r['topic'] for r in read_interests(self.db, self.domain(), self.clock()) if r['stage'] in {'curious', 'engaged', 'stable'}}
