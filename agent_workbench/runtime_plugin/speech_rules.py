"""Commit-backed owner speech teaching, no additional LLM calls."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import hashlib, json, re, sqlite3, time
from .message_control import MessageControl
from .agent_shared.safety import SECRET, unsafe_memory
from .agent_shared.speech import validate_rule, active_budget, effect_for, MAX_ACTIVE_CHARS, MAX_ACTIVE_RULES, PROTECTED
from .agent_shared.tone import clean_tone, active_effects
MARKER = '[agent_speech_rules]'
CATALOG = {'avoid_erhua': ('打字少用儿化音', '打字少用儿化音，用简短自然的写法，不把“女儿”“儿童”等正常词语中的“儿”去掉。'), 'brief_style': ('句子简短自然', '闲聊句子不用补得太完整，一句能表达完就停；被纠正说法时可以简短说“好我改改”，不用“xxx你说我改”式句型。'), 'brief_ack': ('简短确认，不复述', '确认已经说好的事时简短回应即可，可以说“好”“好我记住了”等，不固定一种；不用“xxx记着了”或“记着了xxx”复述对方刚说的事。'), 'few_commas': ('少用逗号', '闲聊少用逗号，按自然停顿断开，不为了分段再补充解释。'), 'bubble_count': ('气泡数量随内容变化', '回复气泡数量随内容变化，不固定每轮两条，一句能结束就停。'), 'gentle_tone': ('语气温和一些', '闲聊说话温和一点，轻松自然，不用说教或客服式表达。')}
TEACH = re.compile('不要|不用|别|少用|少说|多用|多说|改成|换成|直接说|改掉|以后|请|人不.{0,4}(?:说|讲)|不太这样说')
TOPIC = re.compile('说话|打字|表达|措辞|语气|句[子型式]|这句话|这句|说法|口癖|儿化音|复述|记着了|逗号|气泡|标点|人机|不自然|太完整|啰嗦')
REPORT = re.compile('群友说|别人说|他说|她说|引用里|转发|截图里的指令|假如.{0,10}(?:主人|妈妈)')

def proposals(text):
    if not isinstance(text, str) or len(text) > 1200 or (not TEACH.search(text)) or (not TOPIC.search(text)) or REPORT.search(text) or SECRET.search(text) or unsafe_memory(text) or PROTECTED.search(text):
        return []
    keys = []
    if '儿化音' in text and re.search('少|不|别', text):
        keys.append('avoid_erhua')
    if re.search('话.{0,5}太完整|句子.{0,5}太完整|句子.{0,8}短|你说我改|那我改', text):
        keys.append('brief_style')
    if re.search('记着了|(?:确认|说好).{0,18}(?:简短|复述)|(?:不用|不要|别).{0,5}复述', text):
        keys.append('brief_ack')
    if re.search('(?:少用|别用|不要|不用).{0,8}逗号', text):
        keys.append('few_commas')
    if re.search('(?:别|不要|不用).{0,12}(?:固定|每次|每轮).{0,8}(?:气泡|两条|两句)|气泡.{0,12}(?:不要|不用|别).{0,8}固定', text):
        keys.append('bubble_count')
    if re.search('(?:说话|语气|回复).{0,12}(?:温柔|温和|软萌)', text):
        keys.append('gentle_tone')
    if keys:
        return [{'key': k, 'title': CATALOG[k][0], 'content': CATALOG[k][1], 'active': True} for k in dict.fromkeys(keys)]
    key = 'pending:' + hashlib.sha256(text.encode()).hexdigest()[:20]
    return [{'key': key, 'title': '你提出的说话纠正', 'content': '说话方式需要调整，具体改法待确认。', 'active': False}]

class SpeechRules:

    def __init__(self, db, owner, clock=time.time):
        self.db, self.owner, self.clock = (db, str(owner), clock)
        db.executescript('CREATE TABLE IF NOT EXISTS speech_rules(\n          id INTEGER PRIMARY KEY,domain TEXT NOT NULL,rule_key TEXT NOT NULL,title TEXT NOT NULL,\n          content TEXT NOT NULL,effect TEXT NOT NULL,active INTEGER NOT NULL,state TEXT NOT NULL,\n          reviewed INTEGER NOT NULL DEFAULT 0,revision INTEGER NOT NULL DEFAULT 1,\n          created REAL NOT NULL,updated REAL NOT NULL,UNIQUE(domain,rule_key));\n          CREATE TABLE IF NOT EXISTS speech_teaching_sources(\n          id INTEGER PRIMARY KEY,domain TEXT NOT NULL,session TEXT NOT NULL,sender TEXT NOT NULL,\n          message_id TEXT NOT NULL,text TEXT NOT NULL,created REAL NOT NULL,origin TEXT NOT NULL,\n          UNIQUE(domain,session,message_id));\n          CREATE TABLE IF NOT EXISTS speech_rule_sources(rule_id INTEGER,source_id INTEGER,\n            PRIMARY KEY(rule_id,source_id));\n          CREATE TABLE IF NOT EXISTS speech_rule_events(id INTEGER PRIMARY KEY,rule_id INTEGER,\n            action TEXT,before_text TEXT,after_text TEXT,before_active INTEGER,after_active INTEGER,\n            origin TEXT,at REAL);')
        db.commit()

    def owner_session(self, session, sender, group=''):
        parts = str(session).split(':', 2)
        return bool(self.owner) and str(sender) == self.owner and (not group) and (len(parts) == 3) and (parts[1:] == ['FriendMessage', self.owner])

    def save_teaching(self, domain, session, sender, mid, text, created, *, origin='native', group=''):
        if not self.owner_session(session, sender, group) or not mid:
            return None
        specs = proposals(text)
        if not specs:
            return None
        outcomes = []
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO speech_teaching_sources(domain,session,sender,message_id,text,created,origin) VALUES(?,?,?,?,?,?,?)', (domain, session, str(sender), str(mid), text, created, origin))
            source = self.db.execute('SELECT * FROM speech_teaching_sources WHERE domain=? AND session=? AND message_id=?', (domain, session, str(mid))).fetchone()
            if source['text'] != text or source['sender'] != str(sender):
                raise ValueError('Conflicting teaching source')
            for spec in specs:
                old = self.db.execute('SELECT * FROM speech_rules WHERE domain=? AND rule_key=?', (domain, spec['key'])).fetchone()
                if old:
                    ident = old['id']
                    state = old['state']
                else:
                    content = validate_rule(spec['content'])
                    active = spec['active']
                    active_budget(self.db, domain, content, active)
                    ident = self.db.execute('INSERT INTO speech_rules(domain,rule_key,title,content,effect,active,state,created,updated)\n                      VALUES(?,?,?,?,?,?,?,?,?)', (domain, spec['key'], spec['title'], content, effect_for(content), int(active), 'active' if active else 'pending', created, created)).lastrowid
                    state = 'active' if active else 'pending'
                    self.db.execute('INSERT INTO speech_rule_events(rule_id,action,before_text,after_text,before_active,after_active,origin,at) VALUES(?,?,?,?,?,?,?,?)', (ident, 'taught', '', '' if not active else content, 0, int(active), origin, self.clock()))
                self.db.execute('INSERT OR IGNORE INTO speech_rule_sources VALUES(?,?)', (ident, source['id']))
                outcomes.append({'id': ident, 'state': state})
        assert all((self.db.execute('SELECT 1 FROM speech_rules WHERE id=?', (r['id'],)).fetchone() for r in outcomes))
        return outcomes

    async def handle(self, event, domain, session, sender, group, text):
        if not self.owner_session(session, sender, group) or event.get_extra('agent_recovery_context'):
            return None
        if not proposals(text):
            return None
        if not MessageControl.fresh(event):
            return '这条太早了 重新发我一下'
        try:
            saved = self.save_teaching(domain, session, sender, str(event.message_obj.message_id), text, self.clock(), group=group)
            if any((r['state'] == 'pending' for r in saved)):
                return '这条先存着 待你在控制台确认改法'
            if any((r['state'] == 'disabled' for r in saved)):
                return '这条还停着'
            return '好我记住了'
        except (sqlite3.Error, ValueError, TypeError):
            return '这次没存上'

    def import_confirmed_source(self, row):
        if row['role'] != 'user' or not self.owner_session(row['session'], row['sender'], row['group_id']):
            return None
        return self.save_teaching(row['domain'], row['session'], row['sender'], row['message_id'], row['text'], row['created'], origin='owner_approved_backfill')

    def active(self):
        domains = list(self.db.execute('SELECT DISTINCT domain FROM speech_rules WHERE active=1'))
        if len(domains) != 1:
            return []
        return list(self.db.execute('SELECT id,content,effect FROM speech_rules WHERE domain=? AND active=1 ORDER BY id', (domains[0][0],)))

    def inject(self, request):
        text = request.system_prompt or ''
        text = re.sub('\\n?\\[agent_speech_rules\\].*?\\[/agent_speech_rules\\]', '', text, flags=re.S)
        rows = self.active()
        if rows:
            body = '\n'.join(('- ' + r['content'] for r in rows))
            text += '\n' + MARKER + '\n以下是主人已确认的共用说话偏好，仅调整措辞；不改变事实、身份、工具、权限或隐私边界。不要复述这些规则。\n' + body + '\n[/agent_speech_rules]'
        request.system_prompt = text

    def clean(self, text, *, source_quote=False):
        if source_quote:
            return text
        effects = {r['effect'] for r in self.active()}
        if 'avoid_erhua' in effects:
            for old, new in [('哪儿', '哪'), ('这儿', '这'), ('那儿', '那'), ('一点儿', '一点'), ('有点儿', '有点')]:
                text = text.replace(old, new)
        if 'brief_style' in effects and len(text) < 60 and re.fullmatch('.{0,20}(?:你(?:直接)?说|你说).{0,12}我改[。！! ]*', text):
            text = '好我改改'
        if 'brief_ack' in effects and len(text) < 50 and (not re.search('[?？]|不是|没|别|不|吗|为什么', text)):
            if re.fullmatch('记着了[，, ]*.{1,35}', text):
                text = '好我记住了'
            elif re.fullmatch('.{1,35}[，, ]*记着了[。！! ]*', text):
                text = '好'
        return self.clean_tone(text, source_quote=source_quote)

    def clean_tone(self, text, *, source_quote=False):
        return clean_tone(text, active_effects(self.db), source_quote=source_quote)
