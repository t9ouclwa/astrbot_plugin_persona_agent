"""Fresh owner-directed repair of a uniquely verified accidental error post."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio
import hashlib
import json
import re
import time
try:
    from .error_guard import has_internal_error
    from .owner_dispatch import CONFIRM
except ImportError:
    from error_guard import has_internal_error
    from owner_dispatch import CONFIRM
REPAIR = re.compile('^(?:(?:那|现在|你|当前角色|当前角色|自己|请|帮我|去|到)\\s*)*(?:(?:原群|刚才那个群|群里|(?:群)?(?P<group>\\d{3,12})(?:群|里)?)\\s*)?(?:圆回去|圆回来|解释一下|澄清一下|把刚才的报错解释一下)(?:吧|呗|啊)?[。！!\\s]*$')
POLICY = '【明确授权后主动解释误发】真实owner在私聊明确说“你自己圆回去”“去群里解释一下”时，程序可以核验近两小时自己误发错误的唯一原群后直接解释，不必再索要一遍完整原文或重复确认。有多个可能群才问目标，无法核实原消息就说明缺的信息，不能说完全发不了群消息。知情虚构角色扮演里允许简短日常借口，例如“刚才手机卡了一下，发错内容了”或“复制粘贴没删干净，别管那条”，不固定复用、不展开调试术语。这些是角色台词，不是实际设备诊断；owner正式管理模式询问接口故障时仍按真实日志说明。是否真的发出、是否撤回等执行结果不能编，必须以真实回执为准。'

def body_of(message):
    value = message.get('message') or message.get('content') or ''
    if isinstance(value, str):
        return value[:4000]
    if not isinstance(value, list):
        return ''
    return ''.join((str(c.get('data', {}).get('text', '')) for c in value if isinstance(c, dict) and c.get('type') == 'text'))[:4000]

def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()

class ErrorRepair:

    def __init__(self, dispatch):
        self.dispatch = dispatch
        self.control = dispatch.control
        self.db = dispatch.db
        self.db.execute('CREATE TABLE IF NOT EXISTS owner_error_repair_targets (\n            session TEXT PRIMARY KEY,candidates TEXT,expires REAL)')
        self.db.execute('CREATE TABLE IF NOT EXISTS owner_error_repairs (\n            domain TEXT,group_id TEXT,source_id TEXT,state TEXT,receipt TEXT,\n            command_id TEXT,PRIMARY KEY(domain,group_id,source_id))')
        self.db.commit()

    def context_kind(self, event):
        rows = self.db.execute('SELECT role,text FROM messages WHERE session=? AND created>? ORDER BY created DESC,id DESC LIMIT 10', (str(event.unified_msg_origin), time.time() - 1800)).fetchall()
        for role, text in rows:
            if re.search('课表|上课时间|几点上课', text):
                return ('course', rows)
            if re.search('报错|request_id|调试信息|接口错误|发错内容|复制粘贴|手机卡', text, re.I):
                return ('error', rows)
        return (None, rows)

    async def find(self, event, group):
        if not await self.dispatch.member(event, group):
            return []
        try:
            data = await self.control.call(event, 'get_group_msg_history', group_id=int(group), count=100)
        except Exception:
            return []
        if not isinstance(data, dict) or str(data.get('group_id', group)) != group:
            return []
        found = []
        for message in data.get('messages', []) if isinstance(data.get('messages'), list) else []:
            if not isinstance(message, dict):
                continue
            try:
                stamp = float(message.get('time', 0))
                mid = str(message.get('message_id', ''))
            except (TypeError, ValueError):
                continue
            if not 0 <= time.time() - stamp <= 7200 or not mid.lstrip('-').isdigit():
                continue
            if str(message.get('group_id', group)) != group:
                continue
            sender = str((message.get('sender') or {}).get('user_id') or message.get('user_id', ''))
            text = body_of(message)
            if sender == str(event.get_self_id()) and has_internal_error(text):
                found.append({'group': group, 'id': mid, 'hash': digest(text), 'at': stamp})
        return sorted(found, key=lambda x: x['at'])[-1:]

    async def handle(self, event):
        if not self.dispatch.allowed(event):
            return None
        text = self.control.command_text(event)
        session, source = self.dispatch.key(event)
        if not source:
            return None
        command = REPAIR.fullmatch(text)
        explicit = bool(command)
        pending = self.db.execute('SELECT candidates,expires FROM owner_error_repair_targets WHERE session=?', (session,)).fetchone()
        selection = bool(re.fullmatch('(?:群)?\\s*\\d{3,12}(?:群)?', text) and pending and (pending[1] >= time.time()))
        proposal = self.db.execute('SELECT state FROM owner_group_proposals WHERE session=?', (session,)).fetchone()
        if not selection and proposal and (proposal[0] in ('draft', 'prepared', 'submitted')):
            return None
        kind, rows = self.context_kind(event)
        confirmation = bool(CONFIRM.fullmatch(text) and kind == 'error' and any((role == 'assistant' and re.search('群|圆|解释|发错|复制粘贴|手机卡', value) for role, value in rows[:4])))
        if not (explicit or selection or confirmation):
            return None
        if kind == 'course' and (not selection):
            return None
        if not self.dispatch.fresh(event):
            return '这是补读的旧请求，不自动去群里发消息'
        replay = self.db.execute('SELECT result FROM owner_group_commands WHERE session=? AND source_id=?', (session, source)).fetchone()
        if replay:
            return replay[0]
        if kind != 'error' and (not selection):
            return '你想让我去哪个群解释哪条消息？给我群号或把那条消息发来'
        self.db.execute('INSERT OR REPLACE INTO owner_dispatch_turns VALUES(?,?)', (session, source))
        self.db.commit()
        if command and command['group']:
            group = command['group']
            variants = ['刚才手机卡了一下，发错内容了，忽略那条就好', '刚才复制粘贴没删干净，发错了，别管那条']
            return await self.dispatch.execute(event, group, variants[int(digest(group + source)[:8], 16) % 2])
        if selection:
            group = re.search('\\d{3,12}', text)[0]
            candidates = [c for c in json.loads(pending[0]) if c['group'] == group]
            if not candidates:
                return '这个群不在刚才核实的候选里，没有发送'
        else:
            results = await asyncio.gather(*(self.find(event, g) for g in sorted(self.control.groups())))
            candidates = [item for result in results for item in result]
        if not candidates:
            return '没找到近两小时内能核实的那条误发；给我原群号和要解释的消息就能继续'
        if len(candidates) > 1:
            self.db.execute('INSERT OR REPLACE INTO owner_error_repair_targets VALUES(?,?,?)', (session, json.dumps(candidates), time.time() + 300))
            self.db.commit()
            return '有不止一个可能的群，你要我去哪个？\n' + '、'.join((c['group'] for c in candidates))
        item = candidates[0]
        group = item['group']
        if group not in self.control.groups():
            return '这个群目前没开放，没有发送'
        domain = 'qq:' + str(event.get_self_id())
        key = (domain, group, item['id'])
        previous = self.db.execute('SELECT state FROM owner_error_repairs WHERE domain=? AND group_id=? AND source_id=?', key).fetchone()
        if previous:
            return '那条已经处理过了，不再重复刷一条解释'
        try:
            original = await self.control.call(event, 'get_msg', message_id=int(item['id']))
            sender = str((original.get('sender') or {}).get('user_id') or original.get('user_id', ''))
            if str(original.get('group_id', '')) != group or sender != str(event.get_self_id()) or digest(body_of(original)) != item['hash']:
                return '原群或原消息对不上，没有发送'
            if not has_internal_error(body_of(original)):
                return '这不是刚才核实的误发，没有发送'
        except Exception:
            return '这次没核实到原消息，没有发送'
        self.db.execute('INSERT INTO owner_error_repairs VALUES(?,?,?,?,?,?)', (*key, 'submitted', '', source))
        self.db.commit()
        variants = ['刚才手机卡了一下，发错内容了，忽略那条就好', '刚才复制粘贴没删干净，发错了，别管那条']
        body = variants[int(item['hash'][:8], 16) % len(variants)]
        result = await self.dispatch.execute(event, group, body)
        receipt = self.db.execute('SELECT state,receipt FROM owner_group_commands WHERE session=? AND source_id=?', (session, source)).fetchone()
        state, ack = receipt if receipt else ('failed', '')
        self.db.execute('UPDATE owner_error_repairs SET state=?,receipt=? WHERE domain=? AND group_id=? AND source_id=?', (state, ack, *key))
        self.db.execute('DELETE FROM owner_error_repair_targets WHERE session=?', (session,))
        self.db.commit()
        return result
