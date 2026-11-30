"""Owner-private, receipt-verified correction of the bot's own public schedule."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
from datetime import datetime, timezone
try:
    from .timetable import COURSE, campus_now, weekday
except ImportError:
    from timetable import COURSE, campus_now, weekday
COMMAND = re.compile('^/?(?:那|现在|请|麻烦|你|当前角色|当前角色|帮我|去|到|在)*\\s*(?:群里|原群|刚才那个群|刚才的群|(?:群\\s*)?\\d{3,12})\\s*(?:帮我|把课表|把上课时间)?(?:纠正|更正|澄清)(?:一下|下)?(?:课表|上课时间|刚才那句|刚才的话)?(?:吧|呗|啊|好吗)?[。！!？?\\s]*$')

class TimetableCorrection:

    def __init__(self, timetable, control):
        self.timetable = timetable
        self.control = control
        self.db = timetable.db
        self.db.execute('CREATE TABLE IF NOT EXISTS timetable_corrections (\n            domain TEXT,group_id TEXT,source_id TEXT,revision INTEGER,\n            receipt_id TEXT,state TEXT,created REAL,\n            PRIMARY KEY(domain,group_id,source_id,revision))')
        self.db.commit()

    @staticmethod
    def text(message):
        chain = message.get('message') or message.get('content') or []
        if isinstance(chain, str):
            return re.sub('\\[CQ:[^]]+\\]', '', chain)[:1000]
        return ''.join((str(c.get('data', {}).get('text', '')) for c in chain if isinstance(c, dict) and c.get('type') == 'text'))[:1000]

    async def membership(self, event, group):
        try:
            member = await self.control.call(event, 'get_group_member_info', group_id=int(group), user_id=int(event.get_sender_id()), no_cache=True)
            return isinstance(member, dict) and str(member.get('user_id', '')) == str(event.get_sender_id())
        except Exception:
            return False

    async def candidates(self, event, group, domain):
        if not await self.membership(event, group):
            return []
        try:
            data = await self.control.call(event, 'get_group_msg_history', group_id=int(group), count=50)
        except Exception:
            return []
        if not isinstance(data, dict) or str(data.get('group_id', group)) != group:
            return []
        messages = data.get('messages', [])
        if not isinstance(messages, list):
            return []
        now = time.time()
        found = []
        previous_self = []
        for message in sorted((m for m in messages if isinstance(m, dict)), key=lambda m: float(m.get('time', 0) or 0)):
            if str(message.get('group_id', group)) != group:
                continue
            if str((message.get('sender') or {}).get('user_id') or message.get('user_id', '')) != str(event.get_self_id()):
                continue
            mid = str(message.get('message_id', ''))
            stamp = float(message.get('time', 0) or 0)
            if not mid.lstrip('-').isdigit() or not 0 <= now - stamp <= 1800:
                continue
            body = self.text(message)
            topic = body + ' ' + ' '.join((t for at, t in previous_self[-3:] if stamp - at < 300))
            previous_self.append((stamp, body))
            if not COURSE.search(topic):
                continue
            if not COURSE.search(body) and (not re.search('那节|那一节|开课', body)) and (not re.fullmatch('(?:早上|上午|下午|晚上)?[零一二三四五六七八九十两\\d]{1,3}点(?:半)?[啊呀呢 ]*', body)):
                continue
            if re.search('你.{0,8}(?:有课|上课)|如果|假如|之前|上次|[“「"]', body):
                continue
            sent_day = campus_now(datetime.fromtimestamp(stamp, timezone.utc)).weekday()
            day = sent_day if '今天' in body else weekday(body, weekday(' '.join((t for _, t in previous_self[-4:-1])), sent_day))
            if not self.timetable.conflict(domain, body, day):
                continue
            found.append({'group': group, 'id': mid, 'text': body, 'day': day, 'time': stamp})
        return found[-1:]

    async def handle(self, event):
        text = self.control.command_text(event)
        if not COMMAND.fullmatch(text):
            return None
        if event.get_group_id() or str(event.get_sender_id()) != str(self.control.config.get('owner_id')):
            return None
        extra = getattr(event, 'get_extra', lambda key: None)
        if extra('agent_recovery_context') or time.time() - float(getattr(event.message_obj, 'timestamp', time.time())) > 120:
            return '这是补读的旧纠正请求，没有自动发群，需要的话现在再叫我纠正'
        domain = 'qq:' + str(event.get_self_id())
        if not COURSE.search(text):
            recent = self.db.execute('SELECT text FROM messages WHERE domain=? AND session=? AND created>? ORDER BY created DESC LIMIT 6', (domain, str(event.unified_msg_origin), time.time() - 600)).fetchall()
            if not any((COURSE.search(row[0]) for row in recent)):
                return None
        if self.timetable.week(domain) is None:
            return '课表还没固定，先把课表定好才能纠正'
        group_match = re.search('\\d{3,12}', text)
        groups = {group_match[0]} if group_match else self.control.groups()
        if not groups <= self.control.groups():
            return '这个群还没开放，没有发送'
        candidates = []
        for group in sorted(groups):
            candidates.extend(await self.candidates(event, group, domain))
        if not candidates:
            return '没找到近半小时内能核实的课表误报，没有发消息'
        if len(candidates) != 1:
            return '有不止一个群需要核对，请说“去 群号 纠正课表”，这次没发'
        item = candidates[0]
        revision = self.db.execute('SELECT revision FROM character_timetable WHERE domain=?', (domain,)).fetchone()[0]
        key = (domain, item['group'], item['id'], revision)
        prior = self.db.execute('SELECT state FROM timetable_corrections WHERE domain=? AND group_id=? AND source_id=? AND revision=?', key).fetchone()
        if prior:
            return '这条已经处理过了，不重复发'
        try:
            original = await self.control.call(event, 'get_msg', message_id=int(item['id']))
            if not isinstance(original, dict) or str(original.get('group_id', '')) != item['group']:
                return '原消息的群无法核实，没有发送'
            sender = str((original.get('sender') or {}).get('user_id') or original.get('user_id', ''))
            if sender != str(event.get_self_id()) or self.text(original) != item['text']:
                return '原消息不是刚才核实的当前角色发言，没有发送'
            if not await self.membership(event, item['group']):
                return '群成员权限无法核实，没有发送'
            body = '刚才报错课表了，' + self.timetable.summary(domain, item['day'])
            self.db.execute('INSERT INTO timetable_corrections VALUES(?,?,?,?,?,?,?)', (*key, '', 'submitted', time.time()))
            self.db.commit()
            result = await self.control.call(event, 'send_group_msg', group_id=int(item['group']), message=[{'type': 'reply', 'data': {'id': item['id']}}, {'type': 'text', 'data': {'text': body}}])
            if not isinstance(result, dict) or not result.get('message_id'):
                return '没拿到发送回执，先核对群里，不重复发'
            self.db.execute('UPDATE timetable_corrections SET state=?,receipt_id=? WHERE domain=? AND group_id=? AND source_id=? AND revision=?', ('sent', str(result['message_id']), *key))
            self.db.commit()
            return '已在原群引用那条消息纠正课表了'
        except Exception:
            return '这次没有确认纠正成功，先核对群里，不自动重发'
