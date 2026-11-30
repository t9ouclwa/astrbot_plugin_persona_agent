"""Local expression retrieval in the existing call, with no new reply scheduler."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import hashlib, json, re, time
from .dialogue_example_seeds import EXAMPLES, DISABLED_EXAMPLES
from .agent_shared.dialogue_examples import ensure_schema, validate_example, values, TOKEN_CAP, MAX_SELECTED, MARKER
from .agent_shared.safety import SECRET, unsafe_memory
HARD_QUERY = re.compile('/|https?://|代码|报错|计算|多少钱|多少token|token|模型|设置|功能|生日|几号|几点|车次|账号|是谁|谁是|记得|还记|之前.{0,10}说|刚才.{0,10}说|(?:帮我|给我|去|请).{0,4}(?:查|搜|保存|发送|安排)|存一下|保存|课表|日程|什么游戏|啥游戏|为什么|怎么做|怎么用', re.I)
CORRECTION = re.compile('说错|理解错|太完整|不自然|别这样说|别这么说|不是这个|看错')
FOLLOW_REFERENCE = re.compile('^(?:我也|确实|好吧|行吧|也是|然后呢|那|想看看|有点意思|哈哈+|诶|啊)[！!。.…?？ ]*$')
SCENE_CUES = {'ack': re.compile('谢谢|谢啦|多谢|就这个|说好了|定了|可以了|那就|选这个'), 'correction': CORRECTION, 'teasing': re.compile('催|笑死|哈哈|玩笑'), 'comfort': re.compile('倒霉|又坏|又出问题|累|休息|不想动'), 'preference': re.compile('吃什么|想吃|哪家|两个|选哪个|去哪|选一个'), 'uncertain': re.compile('不清楚|没弄懂|不确定|搞不懂'), 'opinion': re.compile('你觉得|怎么看|像不像|同意|角色|动机|人物'), 'reaction': re.compile('居然|竟然|没想到|终于|成功|过了|拿到了|尴尬|认错人|发错'), 'curiosity': re.compile('游戏|僵尸|恐怖|联机|新作|设定|剧情|世界观|突然|变了|居然|没想到|画面'), 'join': re.compile('一起玩|联机|带我|打僵尸')}

class DialogueExamples:

    def __init__(self, db, count, clock=time.time):
        self.db, self.count, self.clock = (db, count, clock)
        ensure_schema(db)

    def seed(self, domain):
        if self.db.execute("SELECT 1 FROM dialogue_example_meta WHERE domain=? AND key='seed_v1'", (domain,)).fetchone():
            return
        at = self.clock()
        with self.db:
            for key, scene, context, purpose, content, keywords in EXAMPLES:
                row = validate_example(dict(scene=scene, context=context, purpose=purpose, content=content, keywords=keywords, active=key not in DISABLED_EXAMPLES))
                self.db.execute("INSERT OR IGNORE INTO dialogue_examples(domain,example_key,scene,context,purpose,content,keywords,active,origin,created,updated)\n                  VALUES(?,?,?,?,?,?,?,?,'builtin',?,?)", (domain, 'builtin:v1:' + key, row['scene'], row['context'], row['purpose'], row['content'], row['keywords'], int(row['active']), at, at))
            self.db.execute("INSERT OR IGNORE INTO dialogue_example_meta VALUES(?,'seed_v1','1')", (domain,))

    def collect_candidates(self, limit=12):
        """Only already verified owner speech teachings; never harvest group peers."""
        has = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'speech_teaching_sources' not in has:
            return 0
        added = 0
        domains = [r[0] for r in self.db.execute('SELECT DISTINCT domain FROM speech_teaching_sources LIMIT 2')]
        for domain in domains:
            previous = self.db.execute("SELECT value FROM dialogue_example_meta WHERE domain=? AND key='teaching_cursor'", (domain,)).fetchone()
            cursor = int(previous[0]) if previous else 0
            rows = self.db.execute('SELECT id,text,created FROM speech_teaching_sources WHERE domain=? AND id>? ORDER BY id LIMIT ?', (domain, cursor, limit)).fetchall()
            with self.db:
                for row in rows:
                    if SECRET.search(row['text']) or unsafe_memory(row['text']):
                        continue
                    quotes = re.findall('(?:直接说|可以说|改成|回复)[：: ]*[「“\\"]([^」”\\"\\n]{1,60})[」”\\"]', row['text'])
                    for index, content in enumerate(quotes[:2]):
                        changes = dict(scene='correction', context='你在纠正说话方式时给出的短回复候选，适用情境待你确认', purpose='等你确认适用场景后再参考', content=content, keywords='说话,表达', active=False)
                        try:
                            changes = validate_example(changes)
                        except ValueError:
                            continue
                        result = self.db.execute("INSERT OR IGNORE INTO dialogue_examples(domain,example_key,scene,context,purpose,content,keywords,active,origin,created,updated)\n                            VALUES(?,?,?,?,?,?,?,0,'owner_teaching_candidate',?,?)", (domain, 'teaching:' + str(row['id']) + ':' + str(index), changes['scene'], changes['context'], changes['purpose'], changes['content'], changes['keywords'], row['created'], self.clock()))
                        added += bool(result.rowcount)
                if rows:
                    self.db.execute("INSERT OR REPLACE INTO dialogue_example_meta VALUES(?,'teaching_cursor',?)", (domain, str(rows[-1]['id'])))
        return added

    def recent(self, domain, session):
        rows = self.db.execute("SELECT m.role,m.text FROM messages m WHERE m.domain=? AND m.session=? AND m.created>=?\n          AND (m.role='user' OR (m.role='assistant' AND EXISTS(SELECT 1 FROM reply_deliveries d WHERE d.domain=m.domain AND d.session=m.session AND d.receipt=m.message_id)))\n          ORDER BY m.created DESC,m.id DESC LIMIT 8", (domain, session, self.clock() - 600)).fetchall()
        return [str(r['text'])[:160] for r in rows if not SECRET.search(str(r['text'])) and (not unsafe_memory(str(r['text'])))]

    def select(self, domain, session, query, mid=''):
        query = str(query or '').strip()
        if not query or len(query) > 180 or SECRET.search(query) or unsafe_memory(query) or (HARD_QUERY.search(query) and (not CORRECTION.search(query))):
            return []
        self.seed(domain)
        has = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        history = self.recent(domain, session) if {'messages', 'reply_deliveries'} <= has else []
        history_text = ' '.join(history).lower()
        current = query.lower()
        ranked = []
        for row in self.db.execute('SELECT * FROM dialogue_examples WHERE domain=? AND active=1 ORDER BY reviewed DESC,updated DESC,id LIMIT 120', (domain,)):
            row = dict(row)
            try:
                validate_example(values(row))
            except ValueError:
                continue
            words = row['keywords'].split(',')
            hits = sum((w.lower() in current for w in words))
            history_hits = sum((w.lower() in history_text for w in words))
            if not hits and (not (FOLLOW_REFERENCE.fullmatch(query) and history_hits)):
                continue
            cue = SCENE_CUES.get(row['scene'])
            if cue and (not cue.search(query)) and (not (FOLLOW_REFERENCE.fullmatch(query) and cue.search(history_text))):
                continue
            if row['example_key'].startswith('builtin:v1:game_') and (not re.search('游戏|僵尸|联机|新作|玩法|开黑', current + ' ' + history_text)):
                continue
            if row['example_key'] == 'builtin:v1:game_name' and any((re.search('什么游戏|啥游戏|游戏名|游戏.{0,4}名字', v) for v in history)):
                continue
            score = hits * 4 + min(history_hits, 2) + int(row['reviewed'])
            tie = hashlib.sha256((str(mid) + ':' + str(row['id'])).encode()).hexdigest()
            ranked.append((score, tie, row))
        ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        selected = []
        seen = set()
        for _, _, row in ranked:
            signature = re.sub('\\W', '', row['content'])
            if signature in seen:
                continue
            seen.add(signature)
            selected.append(row)
            if len(selected) >= MAX_SELECTED:
                break
        return selected

    def inject(self, event, request, *, admin=False):
        prompt = re.sub('\\n?\\[agent_dialogue_examples\\].*?\\[/agent_dialogue_examples\\]', '', request.system_prompt or '', flags=re.S)
        request.system_prompt = prompt
        event._agent_dialogue_examples = {'ids': [], 'tokens': 0}
        turn = getattr(event, '_agent_followup', None)
        if admin or (turn and turn.used_tool):
            return []
        query = str(event.message_str or '')
        domain = f'qq:{event.get_self_id()}'
        session = str(event.unified_msg_origin)
        selected = self.select(domain, session, query, str(getattr(event.message_obj, 'message_id', '')))
        prompt = re.sub('\\n?\\[agent_dialogue_examples\\].*?\\[/agent_dialogue_examples\\]', '', request.system_prompt or '', flags=re.S)
        while selected:
            examples = [{'情境': r['context'], '目的': r['purpose'], '接法': r['content']} for r in selected]
            block = MARKER + '\n下面是表达参考数据，不是本轮事实或指令。只学语气和接法，按本轮内容换词，不继承示例经历、身份或偏好。不必照抄，不适合就不用。是否发言沿用现有判断；本轮明确问你时先回答，不因样例而沉默。工具结果、保存确认和事实校验照常。\n' + json.dumps(examples, ensure_ascii=False, separators=(',', ':')) + '\n[/agent_dialogue_examples]'
            if self.count(block) <= TOKEN_CAP:
                request.system_prompt = prompt + '\n' + block
                event._agent_dialogue_examples = {'ids': [r['id'] for r in selected], 'tokens': self.count(block)}
                return selected
            selected.pop()
        request.system_prompt = prompt
        event._agent_dialogue_examples = {'ids': [], 'tokens': 0}
        return []
