"""One persistent fictional semester timetable, with a real campus clock."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
from zoneinfo import ZoneInfo
try:
    from .sleep_schedule import saved_sleep
except ImportError:
    from sleep_schedule import saved_sleep
ZONE = calendar_zone()
DAYS = '一二三四五六日'
MARKER = '[agent_campus_calendar]'
COURSE = re.compile('课表|课程|上课|什么课|啥课|哪.{0,2}课|几.{0,2}课|没课|无课|早八')
SELF_QUERY = re.compile('(?:你|当前角色|当前角色).{0,16}(?:课|早八)|(?:课表|上课时间)')
DEFAULT_WEEK = {str(i): [] for i in range(7)}

def campus_now(now=None):
    return shared_campus_now(now)

def weekday(text, fallback):
    found = re.findall('(?:周|星期)([一二三四五六日天])', text)
    return DAYS.index(found[-1].replace('天', '日')) if found else fallback

def hour_word(value):
    if value.isdigit():
        return int(value)
    if value in ('两',):
        return 2
    units = '零一二三四五六七八九'
    if value == '十':
        return 10
    if '十' in value:
        left, right = value.split('十', 1)
        return (units.index(left) if left else 1) * 10 + (units.index(right) if right else 0)
    return units.index(value)

def claimed_hours(text):
    result = []
    for period, raw in re.findall('(早上|上午|中午|下午|晚上|早)?\\s*([零一二三四五六七八九十两\\d]{1,3})(?:点|[:：]\\d{2})', text):
        try:
            value = hour_word(raw)
        except ValueError:
            continue
        if period in ('下午', '晚上') and value < 12:
            value += 12
        if 0 <= value < 24:
            result.append(value)
    if re.search('早八', text):
        result.append(8)
    return result
CALENDAR_QUERY = re.compile('[？?\\s]*(?:(?:当前角色|当前角色|你|请|麻烦|帮我|给我|再|重新|确认|核对|看看|看一下|看|查一下|查|一下|到底|现在|今天|今日|今儿|那|所以|几天|是|的|还)\\s*)*(?:周几|星期几|礼拜几|几月几[号日]|几[号日]|什么日期|什么日子|日期)(?:啊|呀|呢|来着|是啥|是多少|了|吧|吗|看看|一下|再看)*[？?。!！\\s]*')

def calendar_guard(text, query, now=None):
    """Resolve unambiguous current-calendar questions without model recall."""
    if not text:
        return text
    stamp = campus_now(now)
    q = query.strip()
    if CALENDAR_QUERY.fullmatch(q) or q in ('今天', '今日', '今儿'):
        if CALENDAR_QUERY.fullmatch(q) or re.search('(?:周|星期|礼拜)[一二三四五六日天]|[零〇一二三四五六七八九十百\\d]+月[零〇一二三四五六七八九十\\d]+[号日]', text):
            return f'今天是{stamp.year}年{stamp.month}月{stamp.day}日，周{DAYS[stamp.weekday()]}'
    if re.search('昨天|之前|上次|当时|如果|假如|比如|你说|我说过|[“「"]', text):
        return text
    return re.sub('今天(?:是|就是)?(?:周|星期|礼拜)[一二三四五六日天]', '今天周' + DAYS[stamp.weekday()], text)
try:
    from .agent_shared.state import campus_now as shared_campus_now, write_week
except ImportError:
    from agent_shared.state import campus_now as shared_campus_now, write_week

class Timetable:

    def __init__(self, db):
        self.db = db
        db.execute('CREATE TABLE IF NOT EXISTS character_timetable (\n            domain TEXT PRIMARY KEY, days TEXT NOT NULL, revision INTEGER NOT NULL,\n            source TEXT NOT NULL, updated TEXT NOT NULL)')
        db.commit()

    def save(self, domain, days, source):
        try:
            write_week(self.db, domain, days, source, campus_now().isoformat())
        except ValueError as exc:
            raise AssertionError(str(exc)) from exc
        self.db.commit()

    def week(self, domain):
        row = self.db.execute('SELECT days FROM character_timetable WHERE domain=?', (domain,)).fetchone()
        return json.loads(row[0]) if row else None

    def summary(self, domain, day):
        week = self.week(domain)
        if week is None:
            return '课表还没确定，不能临时报具体课程和时间'
        entries = week[str(day)]
        if not entries:
            return '周' + DAYS[day] + '没有固定课'
        parts = [f"{item['start']}的{item['name']}" for item in entries]
        text = '周' + DAYS[day] + '是' + '、'.join(parts)
        if not any((int(item['start'][:2]) >= 12 for item in entries)):
            text += '，下午没课'
        return text

    def hint(self, domain=None, now=None):
        stamp = campus_now(now)
        if domain is None:
            rows = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
            domain = rows[0][0] if len(rows) == 1 else ''
        week = self.week(domain)
        data = {'timezone': str(calendar_zone()), 'date': stamp.date().isoformat(), 'weekday': '周' + DAYS[stamp.weekday()], 'time': stamp.strftime('%H:%M'), 'today': week[str(stamp.weekday())] if week else None, 'weekly_timetable': week, 'today_sleep_exception': saved_sleep(self.db, domain, stamp.date().isoformat())}
        return MARKER + '\n这是部署配置时区下的当前时间和已保存的固定安排，所有群和私聊共用。先核对日期和星期，再回答今天、明天、几点上课；现在还没到上课时间不能说已经上完。这是每次请求实时读取的时钟；旧消息中的日期、模型知识日期和上次回答都不是今天。被要求再看或核对周几时重新按此日期回答，不说我这里仍显示旧日期。每周课程与时间以此表为准，不从聊天里的“今天周几”或旧自述猜日期，不临时换课、添课或改时间。没有固定课不等于没有作业，也不等于群友没课；群友说自己十点有课不是当前角色的课。这只是固定周课表，没有提供节假日调课、具体学期起止或学校公告，不编造放假与临时调课通知。历史自述与课表冲突时按表简短纠正，旧话不覆盖此表。只有today_sleep_exception明确记录了漏掉早八，才允许当天未参加那一节；到对应开始时间后才可说错过，周课表仍有这节课，其他课正常。未实际发送群消息就不能说已纠正；也不要谎称完全不能发群消息，owner有专用纠正入口。\n' + json.dumps(data, ensure_ascii=False) + '\n[/agent_campus_calendar]'

    def inject(self, request, domain, now=None):
        request.contexts = [m for m in list(request.contexts or []) if not (isinstance(m, dict) and isinstance(m.get('content'), str) and m['content'].startswith(MARKER))]
        prompt = getattr(request, 'system_prompt', None) or ''
        prompt = re.sub('\\n?\\[agent_campus_calendar\\].*?\\[/agent_campus_calendar\\]', '', prompt, flags=re.S)
        request.system_prompt = prompt + '\n' + self.hint(domain, now)

    def conflict(self, domain, text, day):
        week = self.week(domain)
        if week is None:
            return False
        entries = week[str(day)]
        starts = {int(item['start'][:2]) for item in entries}
        ends = {int(item['end'][:2]) for item in entries}
        hours = claimed_hours(text)
        if hours and any((h not in starts | ends for h in hours)):
            return True
        if re.search('下午.{0,3}(?:有课|上课|那节|那一节)', text) and (not any((h >= 12 for h in starts))):
            return True
        if re.search('下午.{0,3}(?:没课|没有课|无课)', text) and any((h >= 12 for h in starts)):
            return True
        if entries and re.search('(?:^|[，,\\n])(?:今天|周[一二三四五六日天])?(?:全天|一整天|都)?(?:没课|没有课|无课)', text):
            return True
        if not entries and re.search('我.{0,8}(?:上课|有课)|(?:早八|那节|那一节)', text):
            return True
        all_names = {item['name'] for items in week.values() for item in items}
        for name in all_names:
            if name in text and name not in {item['name'] for item in entries}:
                return True
        return False

    def guard(self, domain, text, query='', history=(), now=None):
        text = calendar_guard(text, query, now)
        if not text or self.week(domain) is None:
            return text
        stamp = campus_now(now)
        if re.search('睡过头|早八.{0,6}(?:没赶上|没去|没上)', text) and (not re.search('如果|假如|昨天|明天|你|他|她|[“「"]', text)):
            decision = saved_sleep(self.db, domain, stamp.date().isoformat())
            missed = decision.get('missed_course') if decision else None
            if not missed or stamp.hour * 60 + stamp.minute < int(missed['start'][:2]) * 60 + int(missed['start'][3:]):
                return '我刚才说错了'
            return text
        if len(set(re.findall('(?:周|星期)([一二三四五六日天])', text))) > 1:
            return text
        self_topic = bool(SELF_QUERY.search(query) or (COURSE.search(text) and '我' in text))
        if not self_topic and re.fullmatch('(?:那|是)?几(?:点|点呀|点啊|时|点上|节课)[?？啊呀呢 ]*', query.strip()):
            self_topic = any((SELF_QUERY.search(t) for t in list(history)[:5]))
        if not self_topic or re.search('假如|如果|例如|比如|你.{0,3}(?:有课|上课)', text):
            return text
        if any((word in query for word in ('今天', '明天', '后天', '昨天'))):
            offset = 2 if '后天' in query else 1 if '明天' in query else -1 if '昨天' in query else 0
            target = (stamp.weekday() + offset) % 7
        elif re.search('(?:周|星期)[一二三四五六日天]', query):
            target = weekday(query, stamp.weekday())
        elif '今天' in text:
            target = stamp.weekday()
        else:
            target = weekday(text, stamp.weekday())
        if self.conflict(domain, text, target):
            return self.summary(domain, target)
        if not re.search('之前|昨天|上次|你说|我说过|[“「"]', text):
            text = re.sub('今天(?:是|就是)?(?:周|星期)[一二三四五六日天]', '今天周' + DAYS[stamp.weekday()], text)
        return text
