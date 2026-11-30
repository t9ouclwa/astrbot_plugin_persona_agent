"""Persistent fictional daily plans and clock-derived current activity."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import hashlib
import json
import re
try:
    from .timetable import campus_now
    from .weekly_outings import WeeklyOutings
    from .sleep_schedule import SleepSchedule, DEFAULTS as SLEEP_DEFAULTS
except ImportError:
    from timetable import campus_now
    from weekly_outings import WeeklyOutings
    from sleep_schedule import SleepSchedule, DEFAULTS as SLEEP_DEFAULTS
MARKER = '[agent_daily_life]'
FIXED_RULES = {'course_priority': 'hard', 'shared_across_sessions': True, 'preserve_plan_after_restart': True, 'elapsed_plan_is_completion_evidence': False, 'weekly_offcampus_awake_ratio': 0.0, 'no_morning_sleep_in_probability': 0.0, 'early_class_oversleep_probability': 0.0}
NOW_QUERY = re.compile('(?:你|当前角色|当前角色).{0,12}(?:在干嘛|干什么|做什么|在哪里|在哪|在忙|下课|上完课|还在上课|现在|睡了没|醒了没)')
LOCATIONS = {'宿舍': '宿舍|寝室|床上|被窝', '教室': '教室|课上|上课', '食堂': '食堂', '图书馆': '图书馆|自习室', '校园': '路上|校园|去教室|回宿舍', '校外': '校外|机厅|商场|书店|电影院|校门口', '家': '在家|家里|老家'}
PLACE_WORDS = '家里|家|老家|宿舍|寝室|床上|被窝|食堂|图书馆|自习室|教室|路上|校园|校外|机厅|商场|书店|电影院|校门口'
PRESENT_PLACE = re.compile('^\\s*(?:我)?(?:现在|这会儿|这会|正在|还|正|就)?(?:是)?(?:在|窝在|躺在|待在|呆在|回到|刚回|刚到)(?:了)?(?:' + PLACE_WORDS + ')')
BARE_PLACE = re.compile('^\\s*(?:' + PLACE_WORDS + ')(?:呢|啊|呀|躺着|躺着玩手机|看手机|休息|睡觉|吃饭)?\\s*$')

def minute(value):
    h, m = value.split(':')
    return int(h) * 60 + int(m)

def clock(value):
    return f'{value // 60:02d}:{value % 60:02d}'

def available(blocks, start, end):
    gaps = []
    cursor = start
    for b in sorted(blocks, key=lambda b: b['start']):
        left, right = (b['start'], b['end'])
        if right <= cursor or left >= end:
            continue
        if left > cursor:
            gaps.append((cursor, min(left, end)))
        cursor = max(cursor, right)
    if cursor < end:
        gaps.append((cursor, end))
    return gaps

def build_day(entries, seed, sleep=None):
    from .runtime_config import build_day_blocks
    return build_day_blocks(entries)

class DailyLife:

    def __init__(self, timetable):
        self.timetable = timetable
        self.db = timetable.db
        self.db.execute('CREATE TABLE IF NOT EXISTS character_day_plans (\n            domain TEXT,date TEXT,revision INTEGER,blocks TEXT,created TEXT,\n            PRIMARY KEY(domain,date))')
        self.db.execute('CREATE TABLE IF NOT EXISTS character_day_plan_history (\n            domain TEXT,date TEXT,revision INTEGER,blocks TEXT,changed TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS character_time_checkpoints (\n            domain TEXT,session TEXT,sender TEXT,source_id TEXT,last_seen REAL,prior_seen REAL,\n            PRIMARY KEY(domain,session,sender))')
        self.db.execute('CREATE TABLE IF NOT EXISTS character_life_policy (\n            domain TEXT PRIMARY KEY,rules TEXT,source TEXT,created TEXT)')
        self.db.commit()
        self.sleep = SleepSchedule(self.db)
        self.outings = WeeklyOutings(self.db, build_day, self.sleep)
        try:
            from .commitments import Commitments
        except ImportError:
            from commitments import Commitments
        self.commitments = Commitments(self)

    def configure_sleep(self, settings):
        for domain, in self.db.execute('SELECT domain FROM character_timetable').fetchall():
            row = self.db.execute('SELECT rules,source,created FROM character_life_policy WHERE domain=?', (domain,)).fetchone()
            rules = {**FIXED_RULES, **(json.loads(row[0]) if row else {})}
            rules['recorded_early_class_oversleep_allowed'] = True
            rules['course_priority'] = 'fixed_timetable_except_recorded_day_exception'
            for key, default in SLEEP_DEFAULTS.items():
                value = settings.get(key, default)
                rules[key] = float(value) if not isinstance(value, bool) and isinstance(value, (int, float)) and (0 <= value <= 1) else default
            self.db.execute('INSERT OR REPLACE INTO character_life_policy VALUES(?,?,?,?)', (domain, json.dumps(rules, ensure_ascii=False), row[1] if row else 'owner_authorized_flexible_daily_life', row[2] if row else campus_now().isoformat()))
        self.db.commit()

    def remember_rules(self, domain, source):
        self.db.execute('INSERT OR REPLACE INTO character_life_policy VALUES(?,?,?,?)', (domain, json.dumps(FIXED_RULES, ensure_ascii=False), source, campus_now().isoformat()))
        self.db.commit()

    def plan(self, domain, now=None):
        stamp = campus_now(now)
        blocks = self.outings.ensure(domain, stamp)
        if blocks is None:
            return None
        blocks = self.commitments.project(domain, stamp, blocks)
        schedule = getattr(self, 'browsing_schedule', None)
        return schedule.project(domain, stamp, blocks) if schedule else blocks

    def state(self, domain, now=None):
        stamp = campus_now(now)
        blocks = self.plan(domain, stamp)
        if blocks is None:
            return None
        position = stamp.hour * 60 + stamp.minute
        index = next((i for i, b in enumerate(blocks) if b['start'] <= position < b['end']))
        current = blocks[index]

        def view(b):
            return {**b, 'start_time': clock(b['start']), 'end_time': clock(b['end'])}
        return {'date': stamp.date().isoformat(), 'time': stamp.strftime('%H:%M:%S'), 'current': view(current), 'minutes_into_current': position - current['start'], 'minutes_until_next': current['end'] - position, 'previous': view(blocks[index - 1]) if index else None, 'next': view(blocks[index + 1]) if index + 1 < len(blocks) else None, 'elapsed_plan_blocks': [view(b) for b in blocks[:index]], 'remaining_plan_blocks': [view(b) for b in blocks[index + 1:]], 'sleep_decision': self.sleep.read(domain, stamp.date().isoformat())}

    def elapsed(self, domain, session, sender, source_id, now=None):
        stamp = campus_now(now).timestamp()
        if not source_id:
            return None
        old = self.db.execute('SELECT source_id,last_seen,prior_seen FROM character_time_checkpoints WHERE domain=? AND session=? AND sender=?', (domain, session, sender)).fetchone()
        prior = old[2] if old and old[0] == str(source_id) else old[1] if old else None
        if not old or old[0] != str(source_id):
            self.db.execute('INSERT OR REPLACE INTO character_time_checkpoints VALUES(?,?,?,?,?,?)', (domain, session, sender, str(source_id), stamp, prior))
            self.db.commit()
        return max(0, int(stamp - prior)) if prior is not None else None

    def hint(self, domain=None, now=None, elapsed=None):
        if domain is None:
            domains = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
            domain = domains[0][0] if len(domains) == 1 else ''
        state = self.state(domain, now)
        rules = self.db.execute('SELECT rules FROM character_life_policy WHERE domain=?', (domain,)).fetchone()
        return MARKER + '\n以下是角色共享的已保存虚构安排和当前时钟，不是现实活动证明。只根据 current、next 和剩余分钟说明当前计划；地点、身份、作息均以部署者配置为准。未安排的空档就是未安排，不推断学校、上课、外出比例或禁止用手机。实际浏览与搜索记录优先于日程推测；计划经过不证明已经完成。自主改变未来空闲活动必须调用工具保存并核对，失败不得宣称成功。所有会话共享同一计划，不把别人的安排当成自己的。\n' + json.dumps({'fixed_life_rules': {**FIXED_RULES, **(json.loads(rules[0]) if rules else {})}, 'current_life_state': state, 'seconds_since_this_sender_last_interaction_in_this_session': elapsed}, ensure_ascii=False) + '\n[/agent_daily_life]'

    def public_guard(self, umo, text, now=None):
        domains = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
        if len(domains) != 1:
            return text
        query = '你现在在干嘛' if re.match('^(?:在|窝在|躺在|刚起床|刚睡醒|刚下课)', text.strip()) else ''
        return self.guard(domains[0][0], text, query, now)

    def inject(self, request, domain, session, sender, source_id, now=None):
        elapsed = self.elapsed(domain, session, sender, source_id, now)
        prompt = getattr(request, 'system_prompt', None) or ''
        prompt = re.sub('\\n?\\[agent_daily_life\\].*?\\[/agent_daily_life\\]', '', prompt, flags=re.S)
        request.system_prompt = prompt + '\n' + self.hint(domain, now, elapsed)
        request.contexts = [m for m in list(request.contexts or []) if not (isinstance(m, dict) and isinstance(m.get('content'), str) and m['content'].startswith(MARKER))]

    def guard(self, domain, text, query='', now=None):
        state = self.state(domain, now)
        if not state or not text:
            return text
        current = state['current']
        active = current['kind'] == 'course'
        current_question = bool(NOW_QUERY.search(query))
        for clause in re.split('[，,。！!？?；;\\n]+', text):
            if re.search('如果|假如|比如|昨天|刚才|之前|以前|下课后|等下课|待会|一会儿|等会|明天|打算|准备去|想去|想在|没在|不在|不是在|哪有|[“「"]', clause):
                continue
            if re.search('^\\s*(?:你|他|她|别人|群友)|(?:你|他|她).{0,3}(?:正在|还在|上课)', clause):
                continue
            if not current_question and (not re.search('我(?:现在|正在|还在|在|刚|已经|这会)', clause)):
                continue
            locative = bool(PRESENT_PLACE.search(clause) or BARE_PLACE.fullmatch(clause))
            off_class = locative and re.search('家|宿舍|寝室|床上|被窝|食堂|图书馆|自习室|校外|机厅|商场|书店|电影院', clause)
            if active and (off_class or re.search('^\\s*(?:我)?(?:现在|正在|在)?(?:逛街|刚睡醒|刚起床)|我已经下课|我下课了', clause) or re.search('(?:刚|已经|终于|总算).{0,4}上完课', clause)):
                return '在上' + current['label'] + '，' + current['end_time'] + '下课'
            names = [item['name'] for entries in self.timetable.week(domain).values() for item in entries]
            named_class = re.search('(?:正在上|还在上|在上|正在听)(?:' + '|'.join((re.escape(name) for name in names)) + ')', clause)
            if not active and (named_class or re.search('(?:我)?(?:现在|正在|还在)?(?:上课呢|在上课|上着课|还没下课)', clause)):
                upcoming = next((b for b in state['remaining_plan_blocks'] if b['kind'] == 'course'), None)
                return '还没上课，' + upcoming['start_time'] + '开始' + upcoming['label'] if upcoming else '今天的课已经没有了，现在' + current['label']
            if not active and re.search('刚下课|刚上完课', clause):
                recent = [b for b in state['elapsed_plan_blocks'] if b['kind'] == 'course']
                position = minute(state['time'][:5])
                if not recent or position - recent[-1]['end'] > 30:
                    return '那节课已经结束一会儿了，现在' + current['label'] if recent else '今天还没上过课，现在' + current['label']
            if not active and locative:
                locations = {place for place, pattern in LOCATIONS.items() if re.search(pattern, clause)}
                if locations and current['location'] not in locations:
                    return '在' + current['location'] + '，' + current['label']
        return text
