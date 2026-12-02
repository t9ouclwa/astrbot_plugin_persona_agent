"""Owner-authorized return to a group topic, quoting a verified missed message."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import secrets
import time
try:
    from .memory import SECRET
    from .forward_context import parts
except ImportError:
    from memory import SECRET
    from forward_context import parts
RESUME = re.compile('^(?:(?:请|麻烦|帮我|你|当前角色|当前角色|现在|那)\\s*)*(?:去|到|在|回).{0,50}群.{0,40}(?:继续|接着|接回|续聊|回复|没聊完|没回)', re.S)
POLICY = '【按需引用接回旧话题】普通群内已经支持select_quote_target，不每条引用，紧接着聊通常不引用。owner私聊明确让你去某群继续旧话题时，先用read_group_context查看实际原群；可选原话会有owner_quote_key，只选择还没回复、仍值得接话且符合该话题的一条，然后调用reply_owner_group_topic直接发引用回复，不需要再等群友艾特。默认查看近30分钟；如果明确要接更早的旧话题，可给read_group_context的lookback_minutes传120，本轮最多近两小时。回复正文直接接原话，不宣告“拉回话题”“这茬还没聊完”，不先说发两条再凭记忆声称成功。若目标群或原话无法唯一核实，就问缺的信息或正常准备文字稿，不猜群号，不拿私聊原文做引用。只能使用本轮实际群记录返回的owner_quote_key，不手写消息ID或CQ码；该工具仅限当前真实owner私聊指令。'

class OwnerTopicReply:

    def __init__(self, dispatch, tracker):
        self.dispatch = dispatch
        self.control = dispatch.control
        self.db = dispatch.db
        self.tracker = tracker

    def allowed(self, event):
        return self.dispatch.allowed(event) and self.dispatch.fresh(event) and bool(RESUME.search(self.control.command_text(event)))

    def group_authorized(self, event, group):
        text = self.control.command_text(event)
        numbers = re.findall('\\d{6,12}', text)
        if numbers:
            return len(set(numbers)) == 1 and group == numbers[0]
        names = getattr(event, '_agent_verified_group_names', {})
        matched = {g for g, name in names.items() if name and len(name) >= 2 and (name in text)}
        if matched:
            return matched == {group}
        if re.search('刚才|那个群|原群', text):
            recent = {r['target'] for r in self.control.status.outcomes(event) if r['action'] == 'group' and r['target'] and (time.time() - r['at'] <= 1800)}
            return recent == {group}
        return False

    def prepare(self, event, request):
        clear_hints(request, 'owner_topic_reply.prepare')
        event._agent_owner_topic_candidates = {}
        if self.allowed(event):
            set_hint(request, 'owner_topic_reply.prepare:policy0', '\n' + POLICY)

    def candidates(self, event, group, rows, stamp, lookback=1800):
        if not self.allowed(event) or not self.group_authorized(event, group):
            return rows
        domain = 'qq:' + str(event.get_self_id())
        prefix = str(event.unified_msg_origin).rsplit(':', 2)[0]
        session = prefix + ':GroupMessage:' + group
        snapshot = getattr(event, '_agent_owner_topic_candidates', None)
        if not isinstance(snapshot, dict):
            return rows
        result = []
        for row in rows:
            row = dict(row)
            mid = str(row.get('message_id', ''))
            sender = str(row.get('sender_id', ''))
            known = self.db.execute("SELECT text,created FROM messages WHERE domain=? AND session=? AND group_id=? AND message_id=? AND sender=? AND role='user' AND created>=?", (domain, session, group, mid, sender, stamp - lookback)).fetchone()
            if known and (not SECRET.search(known[0])) and (not row.get('is_self')) and re.fullmatch('-?\\d{1,20}', mid) and (not self.tracker.answered(domain, session, mid)):
                key = 'oq_' + secrets.token_hex(6)
                snapshot[key] = {'domain': domain, 'session': session, 'group': group, 'id': mid, 'sender': sender, 'text': str(row.get('text', '')), 'at': stamp, 'source_at': stamp - int(row.get('seconds_ago', 0)), 'lookback': lookback, 'source': self.dispatch.key(event)[1]}
                row['owner_quote_key'] = key
            result.append(row)
        return result

    async def reply(self, event, key, body):
        if not self.allowed(event):
            return '本轮没有真实owner私聊续聊指令，没有发送'
        item = getattr(event, '_agent_owner_topic_candidates', {}).get(str(key))
        if not item or time.time() - item['at'] > 180 or item['source'] != self.dispatch.key(event)[1]:
            return '原消息不是本轮已核实的候选，没有发送'
        if time.time() - item['source_at'] > item['lookback']:
            return '原消息已超过本轮查看范围，没有发送'
        if not self.group_authorized(event, item['group']):
            return '当前指令的目标群还不明确，没有发送'
        if self.tracker.answered(item['domain'], item['session'], item['id']):
            return '这条原消息已经回复过，不重复发'
        problem = self.dispatch.validate(item['group'], body)
        if problem:
            return problem
        if re.search('oq_[0-9a-f]{12}|owner_quote_key|reply_owner_group_topic', body):
            return '正文里不能带内部引用参数，没有发送'
        if SECRET.search(body) or re.search('私聊里|私聊时|你私下|保密|你偷偷告诉|别的群|另一个群|其他群', body):
            return '这段涉及私聊或其他会话来源，不能这样发到群里'
        try:
            packet = await self.control.call(event, 'get_msg', message_id=int(item['id']))
            sender = str((packet.get('sender') or {}).get('user_id') or packet.get('user_id', ''))
            if str(packet.get('group_id', '')) != item['group'] or sender != item['sender'] or packet.get('is_recalled'):
                return '原消息的群或发送者核实失败，没有发送'
            if parts(packet.get('message') or packet.get('content') or '')[:600] != item['text']:
                return '原消息内容已经对不上，没有发送'
        except Exception:
            return '当前无法核实那条原消息，没有发送'
        if self.tracker.answered(item['domain'], item['session'], item['id']):
            return '这条刚刚已经回复过，不重复发'
        result = await self.dispatch.execute(event, item['group'], body, reply_to=item['id'])
        receipt = self.db.execute('SELECT state,receipt FROM owner_group_commands WHERE session=? AND source_id=?', self.dispatch.key(event)).fetchone()
        if receipt and receipt[0] == 'sent' and receipt[1]:
            self.tracker.mark(item['domain'], item['session'], item['group'], item['id'], receipt[1], time.time())
        return result
