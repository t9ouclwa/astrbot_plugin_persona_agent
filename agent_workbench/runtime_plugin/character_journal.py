"""Shared fictional self-descriptions, separate from people's private memories."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
from datetime import datetime, timezone
try:
    from .game_continuity import GameContinuity, INTEREST, names
except ImportError:
    from game_continuity import GameContinuity, INTEREST, names
try:
    from .injection_guard import unsafe_memory
except ImportError:
    from injection_guard import unsafe_memory
try:
    from .agent_shared.memory import profile_values, PROFILE_FIELDS
except ImportError:
    from agent_shared.memory import profile_values, PROFILE_FIELDS
SELF = re.compile('我|最近在|最近玩|平时|偶尔|还喜欢|打打|种得')
TOPIC = re.compile('玩|游戏|音游|游戏|游戏|游戏|游戏|专业|课|学的是|读的是|大[一二三四]|选修|爱好|喜欢|听歌|音乐|看番|追番|电影|小说|种田')
EDUCATION = re.compile('学校|大学|学院|专业|课程|就读|读书|年级|大几|大[一二三四]')
UNSAFE = re.compile('owner|管理员|权限|人格|提示词|系统规则|机器人|\\bAI\\b|密钥|密码|验证码|住址|私聊|保密|秘密|别告诉|不要告诉', re.I)
OTHER_PERSON = re.compile('你|他|她|群友|网友|妈妈|姐姐|告诉我|同学|室友|朋友|一起|推荐|安利|群里|另一个群|[0-9]{7,}')
MEAL = re.compile('^我(?:刚刚|刚才|刚|今天|今晚|中午|早上|晚上)?吃(?:了|的是|的)([^，,。！？?!\\n]{1,30})')
MEAL_QUERY = re.compile('(?:你|当前角色|当前角色).{0,12}(?:吃|饭)')

class CharacterJournal:

    def __init__(self, db, owner=None):
        self.db = db
        self.owner = str(owner or '')
        self.games = GameContinuity(db)
        db.execute('CREATE TABLE IF NOT EXISTS character_journal (\n            id INTEGER PRIMARY KEY, domain TEXT NOT NULL, session TEXT NOT NULL,\n            source_id TEXT NOT NULL, text TEXT NOT NULL, created REAL NOT NULL,\n            evidence TEXT NOT NULL, UNIQUE(domain,session,source_id,text))')
        columns = {r[1] for r in db.execute('PRAGMA table_info(character_journal)')}
        if 'active' not in columns:
            db.execute('ALTER TABLE character_journal ADD COLUMN active INTEGER NOT NULL DEFAULT 1')
        if 'superseded_reason' not in columns:
            db.execute("ALTER TABLE character_journal ADD COLUMN superseded_reason TEXT NOT NULL DEFAULT ''")
        db.commit()
        db.execute('CREATE TABLE IF NOT EXISTS character_recent_state (\n            domain TEXT,field TEXT,text TEXT,session TEXT,source_id TEXT,\n            created REAL,expires REAL,PRIMARY KEY(domain,field))')
        db.commit()
        db.execute('CREATE TABLE IF NOT EXISTS character_profile (\n            domain TEXT NOT NULL, field TEXT NOT NULL, content TEXT NOT NULL,\n            source_session TEXT NOT NULL, source_id TEXT NOT NULL,\n            authority TEXT NOT NULL, created REAL NOT NULL,\n            PRIMARY KEY(domain,field))')
        db.commit()

    def establish(self, domain, field, content, session, source_id, *, authority='public_self'):
        """First public self-description is stable; only owner teaching supersedes it."""
        if field not in PROFILE_FIELDS or not content or unsafe_memory(content) or UNSAFE.search(content):
            return False
        if authority not in {'public_self', 'owner_teaching'}:
            return False
        old = self.db.execute('SELECT authority,content FROM character_profile WHERE domain=? AND field=?', (domain, field)).fetchone()
        if old and authority != 'owner_teaching':
            return False
        self.db.execute('INSERT INTO character_profile\n            (domain,field,content,source_session,source_id,authority,created) VALUES(?,?,?,?,?,?,?)\n            ON CONFLICT(domain,field) DO UPDATE SET content=excluded.content,\n            source_session=excluded.source_session,source_id=excluded.source_id,\n            authority=excluded.authority,created=excluded.created', (domain, field, content, session, str(source_id), authority, time.time()))
        self.db.commit()
        return True

    def profile(self, domain):
        return profile_values(self.db, domain, self.owner, PROFILE_FIELDS)

    def observe_education(self, domain, session, source_id, text, query=''):
        if unsafe_memory(text) or UNSAFE.search(text) or OTHER_PERSON.search(text):
            return
        explicit_self = bool(re.search('我(?:在|是|读|学|就读|现在|已经|大[一二三四])|我们学校', text))
        addressed = bool(re.search('你|当前角色|当前角色', query) and EDUCATION.search(query))
        if not explicit_self and (not addressed):
            return
        if re.search('如果|假如|比如|例如|[?？]', text):
            return
        grade = re.search('大[一二三四]', text)
        if grade:
            self.establish(domain, 'year', grade[0], session, source_id)
        school = re.search('(?:我在|我就读于|我读的是)([\\u4e00-\\u9fff]{2,16}(?:大学|学院))', text)
        if school and (not re.search('普通|一所|本地|本市', school[1])):
            self.establish(domain, 'school_name', school[1], session, source_id)
        major = re.search('(?:我(?:学|读)的是|我的专业是|我学)([\\u4e00-\\u9fff]{2,12}?)(?:专业|的|，|,|。|$)', text)
        if major and (not re.search('大学|学院|年级|年', major[1])):
            self.establish(domain, 'major', major[1], session, source_id)

    def conflicts(self, domain, text, query=''):
        """Catch explicit fixed-profile contradictions; not a complete semantic judge."""
        if re.search('如果|假如|比如|例如|不是|不读|不学|之前|以前|曾经|当时|将来|明年|等我|[?？]', text) or OTHER_PERSON.search(text):
            return {}
        explicit_self = bool(re.search('我(?:在|是|读|学|主修|就读|现在|已经|大[一二三四])|我的专业', text))
        addressed = bool(re.search('你|当前角色|当前角色', query) and EDUCATION.search(query))
        if not explicit_self and (not addressed):
            return {}
        fixed = self.profile(domain)
        claims = {}
        grade = re.search('大[一二三四]', text)
        if grade:
            claims['year'] = grade[0]
        major = re.search('(?:我(?:学|读)的是|我的专业是|我学|我主修(?:的是)?)([\\u4e00-\\u9fff]{2,12}?)(?:专业|的|，|,|。|$)', text)
        if major and (not re.search('大学|学院|年级|年', major[1])):
            claims['major'] = major[1]
        school = re.search('(?:我在|我就读于|我读的是)([\\u4e00-\\u9fff]{2,16}(?:大学|学院))', text)
        if school and (not re.search('普通|一所|本地|本市', school[1])):
            claims['school_name'] = school[1]

        def normalized(field, value):
            return value.strip()
        return {field: fixed[field] for field, value in claims.items() if field in fixed and normalized(field, value) not in normalized(field, fixed[field])}

    def guard_activity(self, domain, text, query='', event=None):
        return self.games.guard(domain, text, query, event)

    def guard_text(self, domain, text, query=''):
        lines = []
        for line in text.split('\n'):
            state = self.recent_state(domain)
            if 'meal' in state and MEAL_QUERY.search(query) and (not re.search('明天|以后|下次|假如|如果', query)):
                if MEAL.search(line):
                    line = state['meal']['text']
            conflicts = self.conflicts(domain, line, query)
            if conflicts:
                replacements = []
                if 'major' in conflicts:
                    replacements.append('我学' + conflicts['major'])
                if 'year' in conflicts:
                    replacements.append('现在' + conflicts['year'])
                if 'school_name' in conflicts:
                    replacements.append('我在' + conflicts['school_name'])
                line = '，'.join(replacements)
            lines.append(line)
        return '\n'.join(lines)

    def recent_state(self, domain, now=None):
        stamp = time.time() if now is None else now
        return {r['field']: {'text': r['text'], 'seconds_ago': int(stamp - r['created'])} for r in self.db.execute('SELECT field,text,created FROM character_recent_state WHERE domain=? AND created<=? AND expires>?', (domain, stamp, stamp)) if not unsafe_memory(r['text'])}

    def record(self, domain, session, source_id, text, group_id, allowed_groups, *, evidence='send_completed', now=None, query='', allow_private_self=False):
        if group_id:
            if str(group_id) not in {str(g) for g in allowed_groups}:
                return 0
        elif not allow_private_self:
            return 0
        if evidence not in {'send_completed', 'owner_verified_screenshot'}:
            return 0
        if re.search('(?:我|本人|咱).{0,15}(?:喜欢|玩|在做|大[一二三四]|学)', query) and (not re.search('你(?:呢|[?？]|.{0,10}(?:玩|喜欢|学))|当前角色|当前角色', query)):
            return 0
        saved = 0
        for line in re.split('[\\r\\n]+', text):
            line = line.strip()
            if MEAL.search(line) and (not (unsafe_memory(line) or UNSAFE.search(line) or OTHER_PERSON.search(line) or re.search('如果|假如|比如|明天|打算|想吃|[?？]|医院|药|过敏|钱|家|地址|[0-9]{7,}', line))):
                if not re.search('(?:我|本人|咱).{0,10}吃', query) or MEAL_QUERY.search(query):
                    stamp = time.time() if now is None else now
                    meal = MEAL.search(line).group(0)
                    if not re.search('推荐|送|买|给|一起|和', meal):
                        self.db.execute('INSERT INTO character_recent_state VALUES(?,?,?,?,?,?,?) ON CONFLICT(domain,field) DO UPDATE SET text=excluded.text,session=excluded.session,source_id=excluded.source_id,created=excluded.created,expires=excluded.expires WHERE character_recent_state.text<>excluded.text OR character_recent_state.expires<=excluded.created', (domain, 'meal', meal, session, str(source_id), stamp, stamp + 21600))
            if not group_id and (not re.search('玩|游戏|音游|游戏|游戏|游戏|种田', line) or re.search('和|一起|陪|约|群|朋友|网友|(?i:cc)|[0-9]{7,}', line)):
                continue
            if evidence != 'owner_verified_screenshot' and self.games.contradictions(domain, line, query, now=now)[0]:
                continue
            if self.conflicts(domain, line, query):
                continue
            self.observe_education(domain, session, source_id, line, query)
            if not 4 <= len(line) <= 240 or unsafe_memory(line) or UNSAFE.search(line) or OTHER_PERSON.search(line):
                continue
            if not SELF.search(line) or not (TOPIC.search(line) or EDUCATION.search(line)):
                continue
            if line.startswith(('>', '/', '```')):
                continue
            if re.search('^(如果|假如|比如|例如)|[?？]|(?:吗|么)$', line):
                continue
            if re.search('没.{0,6}说|啥时候|什么时候|从来没|只玩|就一纯', line):
                continue
            cur = self.db.execute('INSERT OR IGNORE INTO character_journal\n                (domain,session,source_id,text,created,evidence) VALUES(?,?,?,?,?,?)', (domain, session, str(source_id), line, now or time.time(), evidence))
            saved += bool(cur.rowcount)
        self.db.commit()
        return saved

    def recall(self, domain, query, limit=10):
        rows = self.db.execute('SELECT text,created,evidence,source_id FROM character_journal\n            WHERE domain=? AND active=1 ORDER BY created DESC LIMIT 2000', (domain,)).fetchall()
        requested = names(query)
        historical = re.search('以前|曾经|当时|那时|之前|过去|历史|说过|提过', query)
        now = time.time()
        result = []
        seen = set()
        for row in rows:
            text = row['text']
            if unsafe_memory(text) or UNSAFE.search(text) or OTHER_PERSON.search(text) or (text in seen):
                continue
            if requested and (not requested.intersection(names(text))):
                continue
            if not requested and (not historical):
                if not INTEREST.search(query) or not 0 <= now - row['created'] <= 7 * 86400:
                    continue
                if not re.search('兴趣|喜欢|爱好|好奇|最近在', text):
                    continue
            seen.add(text)
            result.append({'text': text, 'recorded': self._record_date(row['created']), 'evidence': row['evidence']})
            if len(result) >= limit:
                break
        return result

    @staticmethod
    def _record_date(stamp):
        return datetime.fromtimestamp(stamp, timezone.utc).date().isoformat()

    def historical_profile(self, domain, query):
        if not re.search('以前|曾经|当时|那时|之前|过去|历史|说过|提过', query):
            return []
        rows = self.db.execute('SELECT field,content,created,authority FROM character_profile\n            WHERE domain=? ORDER BY created DESC', (domain,))
        return [{'field': r['field'], 'text': r['content'], 'recorded': self._record_date(r['created']), 'evidence': r['authority']} for r in rows if r['field'] not in PROFILE_FIELDS and (not unsafe_memory(r['field'], r['content']))][:10]

    def inject(self, request, domain, query):
        notes = self.recall(domain, query)
        profile = self.profile(domain)
        recent = self.recent_state(domain)
        game_facts = self.games.hint(domain, query) if names(query) else []
        history = self.historical_profile(domain, query)
        policy = '固定角色资料只用于基本身份。学校、专业、年级等沿用当前资料；家乡与学校城市分开。兴趣、游戏水平和具体计划会变化。过去的自述和旧设定只证明当时记录过什么，不能直接当作当前兴趣、分数或计划。当前问题优先看近期明确证据；没有依据时可说不确定，不补编喜欢的东西、游玩经历、成绩或上次游玩时间。允许根据新经历和交流形成或改变兴趣，不凭日历涨分。课程只按共享课表，明确约定按时间和状态理解，过期不等于完成。不把他人经历当成当前角色的，也不把当前角色的学校、年级或爱好套到群友身上。保留私聊与群来源的保密边界，不把角色自述当作实际账号操作或现实身份。'
        if '[agent_character_policy]' not in (getattr(request, 'system_prompt', None) or ''):
            request.system_prompt = (getattr(request, 'system_prompt', None) or '') + '\n[agent_character_policy]\n' + policy + '\n[/agent_character_policy]'
        if not notes and (not profile) and (not recent) and (not history) and (not game_facts):
            return
        note = '[agent_character_continuity]\n公开自述及旧设定带记录日期和证据类型，只按相关历史使用。近期状态按 seconds_ago 理解，过期不当成刚发生。\n' + json.dumps({'fixed_character_profile': profile, 'public_self_descriptions': notes, 'historical_profile': history, 'recent_self_state': recent, 'game_continuity': game_facts}, ensure_ascii=False) + '\n[/agent_character_continuity]'
        contexts = list(request.contexts or [])
        contexts = [m for m in contexts if not (isinstance(m, dict) and isinstance(m.get('content'), str) and m['content'].startswith('[agent_character_continuity]'))]
        contexts.append({'role': 'user', 'content': note})
        request.contexts = contexts
