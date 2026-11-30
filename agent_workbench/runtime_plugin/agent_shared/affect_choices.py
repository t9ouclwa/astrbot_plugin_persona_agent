"""Source-scoped attention and local affect choices; no inference, sending or scoring."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
from .safety import unsafe_memory, SECRET
from .development import public_topic, canonical_topic, topic_enabled, blocked_entities, tables
TTL = 4 * 3600
CONTEXT_CAP = 260
LABELS = {'respond': '先回应当前内容', 'support': '先接住对方的难处', 'clarify': '先弄清当前问题', 'wait': '先等下文', 'close': '话题可以停在这里', 'quiet': '少打扰，等对方再说', 'explore': '可以在空闲时了解', 'rest': '先休息，稍后再看'}
ABSENCE = re.compile('(?:我|我们|咱们)?(?:要|先|去|准备)?(?:睡(?:了|觉|会)|下线|离线|忙(?:去了|一会)|开会|上课|不聊了|回头聊)|(?:暂时|现在|这会儿|刚才).{0,4}(?:没(?:法|空)|不能|不方便).{0,3}(?:回|聊)|(?:没回|未回复|断网|掉线|不在|没上线)')
DISTRESS = re.compile('(?:我|自己|今天).{0,5}(?:难过|伤心|难受|撑不住|崩溃|想哭|失眠)|(?:帮帮我|救命|求助)')
ACK = re.compile('(?:好(?:的|啊|呀|吧|我记住了)?|嗯(?:嗯)?|知道了|明白了|收到|行|可以|OK|ok|谢谢)[\\s，,。！!～~]*')
LAUGH = re.compile('(?:哈[哈hH]*|[hH]{3,}|笑[死鼠](?:我了|了)?)[\\s。！!～~…]*')
NAME = re.compile('(?:当前角色|当前角色|人呢|在吗|在不在|喂)[\\s。？！?!～~…]*')
QUESTION = re.compile('[？?]|为什么|为啥|怎么|如何|什么|啥|谁|哪里|哪(?:个|里|天|次)|多少|能不能|可不可以|帮我|给我|请你')
TEASE = re.compile('(?:哈哈|笑死|开玩笑|逗你|笨蛋|小笨蛋|笨笨)')
DIRECT_HARM = re.compile('(?:你|当前角色|当前角色).{0,5}(?:滚|去死|闭嘴|有病|真烦|废物)|(?:别|不要|不许).{0,5}(?:再|继续).{0,4}(?:骚扰|冒犯|辱骂)')

def protect_appraisal(data, text):
    """Enforce attribution guards even when the existing evaluator is mistaken."""
    data = {**data, **{k: dict(data[k]) for k in ('self_delta', 'social_delta', 'relationship_delta')}}
    signal = data['signal']
    absence = bool(ABSENCE.search(text))
    distress = bool(DISTRESS.search(text))
    attributed = bool(re.search('他说|她说|转发|引用|截图|[“「>]', text))
    if attributed and signal == 'hurt' and (not distress):
        signal = 'neutral'
    if signal == 'hurt' and (not DIRECT_HARM.search(text)):
        if distress:
            signal = 'distress'
        elif TEASE.search(text):
            signal = 'teasing'
        elif absence:
            signal = 'neutral'
    data['signal'] = signal
    if signal == 'hurt' and (not DIRECT_HARM.search(text)) or absence or distress or (signal in {'neutral', 'teasing', 'distress'}):
        data['relationship_delta'] = {k: 0.0 for k in data['relationship_delta']}
    if distress or signal in {'teasing', 'distress'}:
        data['social_delta'] = {k: max(0.0, v) if k == 'warmth' else min(0.0, v) for k, v in data['social_delta'].items()}
    if signal == 'teasing':
        for k in ('mood', 'confidence'):
            data['self_delta'][k] = max(0.0, data['self_delta'][k])
        data['self_delta']['stress'] = min(0.0, data['self_delta']['stress'])
    if signal == 'neutral' or (absence and (not distress) and (not DIRECT_HARM.search(text))):
        data['signal'] = 'neutral'
        for group in ('self_delta', 'social_delta', 'relationship_delta'):
            data[group] = {k: 0.0 for k in data[group]}
    return data

def choose(text, own, social=None, *, recovery=False):
    """Content takes precedence; no fixed reply or bubble count is selected."""
    text = str(text or '').strip()
    social = social or {}
    low = own.get('energy', 0.6) < 0.35 or own.get('stress', 0.15) > 0.65
    curious = own.get('curiosity', 0.5) > 0.58
    lively = not low and (own.get('mood', 0) > 0.25 or curious)
    mode = 'respond'
    focus = '当前实际内容'
    ask = False
    follow = False
    if recovery:
        focus = '同一聊天里明确未答的消息'
        follow = False
    elif DISTRESS.search(text):
        mode = 'support'
        focus = '对方现在的难处'
        ask = bool(not QUESTION.search(text) and (not low))
    elif QUESTION.search(text) and (not NAME.fullmatch(text)):
        focus = '当前明确问题'
        ask = False
        follow = not low
    elif ABSENCE.search(text):
        mode = 'quiet'
        focus = '对方暂时不方便聊天'
    elif LAUGH.fullmatch(text) or ACK.fullmatch(text):
        mode = 'close'
        focus = '收尾或确认'
    elif NAME.fullmatch(text):
        mode = 'wait'
        focus = '先检查漏回，没有就等下文'
    elif curious:
        focus = '当前话题中还没弄清的一点'
        ask = True
        follow = True
    elif lively:
        focus = '当前有新意、值得接的一点'
        follow = True
    effort = '省话，直接回应必要内容' if low else '按内容决定是否展开'
    if social.get('irritation', 0.1) > 0.55 and mode not in {'support', 'close', 'quiet', 'wait'}:
        effort = '可以简短表达边界，不迁怒、不凭空争吵'
    return {'mode': mode, 'focus': focus, 'ask': ask, 'followup': follow, 'effort': effort, 'guidance': '不复述、不解释来由；没有新意思就停。追问和补充只是可选，不凑气泡。'}

def read_choices(db, limit=24):
    if 'affect_choices' not in tables(db):
        return []
    result = []
    for r in db.execute('SELECT * FROM affect_choices ORDER BY at DESC,rowid DESC LIMIT ?', (limit,)):
        r = dict(r)
        choice = json.loads(r['choice_json'])
        r.pop('choice_json')
        r['choice'] = choice
        r['label'] = LABELS.get(choice.get('mode'), '按当前内容取舍')
        r['evidence'] = ''
        if r['source_id']:
            source = db.execute("SELECT text FROM messages WHERE id=? AND domain=? AND session=? AND sender=? AND role='user'", (r['source_id'], r['domain'], r['session'], r['actor'])).fetchone()
            if not source:
                continue
            if not SECRET.search(source[0]) and (not unsafe_memory(source[0])):
                r['evidence'] = source[0][:60]
        result.append(r)
    return result

class AffectChoices:

    def __init__(self, db):
        self.db = db
        self.count = None
        db.executescript('\n        CREATE TABLE IF NOT EXISTS affect_attention(event_key TEXT PRIMARY KEY,domain TEXT,session TEXT,actor TEXT,source_id INTEGER,at REAL,signal TEXT,topic TEXT);\n        CREATE INDEX IF NOT EXISTS affect_attention_scope ON affect_attention(domain,session,actor,at);\n        CREATE TABLE IF NOT EXISTS affect_choices(choice_key TEXT PRIMARY KEY,domain TEXT,session TEXT,actor TEXT,source_id INTEGER,at REAL,channel TEXT,choice_json TEXT);\n        CREATE INDEX IF NOT EXISTS affect_choices_time ON affect_choices(at);\n        CREATE TRIGGER IF NOT EXISTS affect_source_delete AFTER DELETE ON messages BEGIN\n          DELETE FROM affect_attention WHERE source_id=OLD.id;\n          DELETE FROM affect_choices WHERE source_id=OLD.id;\n        END;\n        ')
        db.commit()

    def observe(self, domain, session, actor, mid, event_key, data, at):
        row = self.db.execute("SELECT id,text FROM messages WHERE domain=? AND session=? AND sender=? AND message_id=? AND role='user'", (domain, session, actor, mid)).fetchone()
        if not row or data['signal'] == 'neutral':
            return
        topic = ''
        for item in data.get('learning', [])[:1] if isinstance(data.get('learning'), list) else []:
            if not isinstance(item, dict):
                continue
            raw = item.get('topic', '')
            quote = item.get('quote', '')
            if isinstance(raw, str) and isinstance(quote, str) and quote and (quote in row['text']) and (raw in quote):
                normalized = canonical_topic(self.db, raw)
                if normalized and public_topic(self.db, normalized) and topic_enabled(self.db, domain, normalized):
                    topic = normalized
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO affect_attention VALUES(?,?,?,?,?,?,?,?)', (event_key, domain, session, actor, row['id'], at, data['signal'], topic))
            self.db.execute('DELETE FROM affect_attention WHERE at<?', (at - TTL,))
            self.db.execute('DELETE FROM affect_choices WHERE at<?', (at - 7 * 86400,))

    def attention(self, domain, session, actor, query, at):
        rows = self.db.execute("SELECT a.*,m.text FROM affect_attention a JOIN messages m ON m.id=a.source_id AND m.domain=a.domain AND m.session=a.session AND m.sender=a.actor AND m.role='user' WHERE a.domain=? AND a.session=? AND a.actor=? AND a.at>? AND a.at<=? ORDER BY a.at DESC LIMIT 4", (domain, session, actor, at - TTL, at)).fetchall()
        blocked = blocked_entities(self.db, domain)
        for row in rows:
            if row['topic'] and (not topic_enabled(self.db, domain, row['topic'])):
                continue
            if ('messages', str(row['source_id'])) in blocked or unsafe_memory(row['text']) or SECRET.search(row['text']):
                continue
            if row['topic'] and row['topic'] in query:
                return {'signal': row['signal'], 'topic': row['topic'], 'source_id': row['source_id']}
            if at - row['at'] < 1800 and re.search('刚才|上面|那个|这件事|接着|继续', query):
                return {'signal': row['signal'], 'source_id': row['source_id'], 'same_chat_excerpt': row['text'][:60]}
        return None

    def for_event(self, event, state, *, now=None):
        cached = getattr(event, '_agent_affect_choice', None)
        if cached is not None:
            return cached
        at = time.time() if now is None else now
        domain = 'qq:' + str(event.get_self_id())
        session = str(event.unified_msg_origin)
        actor = str(event.get_sender_id())
        recovery = bool(event.get_extra('agent_recovery_context')) if hasattr(event, 'get_extra') else False
        choice = choose(event.message_str, state['self'], state['social'], recovery=recovery)
        attention = self.attention(domain, session, actor, str(event.message_str), at)
        if attention and choice['mode'] == 'respond':
            choice['attention'] = attention
        event._agent_affect_choice = choice
        mid = str(getattr(getattr(event, 'message_obj', None), 'message_id', ''))
        source = self.db.execute("SELECT id FROM messages WHERE domain=? AND session=? AND sender=? AND message_id=? AND role='user'", (domain, session, actor, mid)).fetchone()
        if source:
            self.record('chat:' + domain + ':' + session + ':' + mid, domain, session, actor, source[0], at, 'chat', choice)
        return choice

    def hint(self, choice):
        hint = {k: v for k, v in choice.items() if k not in {'attention'}}
        attention = choice.get('attention')
        if attention:
            hint['same_chat_attention'] = {k: v for k, v in attention.items() if k != 'source_id'}
        content = json.dumps(hint, ensure_ascii=False)
        if self.count and self.count(content) > CONTEXT_CAP:
            hint.pop('same_chat_attention', None)
            hint.pop('guidance', None)
        return hint

    def record(self, key, domain, session, actor, source, at, channel, choice):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO affect_choices VALUES(?,?,?,?,?,?,?,?)', (key, domain, session, actor, source, at, channel, json.dumps(choice, ensure_ascii=False)))
            self.db.execute('DELETE FROM affect_choices WHERE at<?', (at - 7 * 86400,))

    def exploration(self, rows, own, domain, at):
        low = own.get('energy', 0.6) < 0.3 or own.get('stress', 0.15) > 0.75
        if low:
            self.record('idle:' + domain + ':' + str(int(at // 3600)), domain, '', '', None, at, 'exploration', {'mode': 'rest', 'focus': '精力或压力暂不适合探索', 'status': '暂缓，没有消耗探索次数'})
            return []
        topics = {r[0] for r in self.db.execute("SELECT DISTINCT a.topic FROM affect_attention a JOIN messages m ON m.id=a.source_id AND m.domain=a.domain AND m.session=a.session AND m.sender=a.actor AND m.role='user' WHERE a.domain=? AND a.at>? AND a.at<=? AND a.signal='interest' AND a.topic<>''", (domain, at - TTL, at)) if public_topic(self.db, r[0]) and topic_enabled(self.db, domain, r[0])}
        result = sorted(rows, key=lambda r: (r['topic'] in topics, bool(r.get('question'))), reverse=True)
        return [{**r, **({'attention': '近期对这个公开主题产生好奇；可选，不强迫'} if r['topic'] in topics else {})} for r in result]
