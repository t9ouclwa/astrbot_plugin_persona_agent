"""Expose real command outcomes to the owner without re-executing commands."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
MARKER = '[agent_dispatch_status]'
DISABLED_SENDERS = {'send_message_to_user'}
DENIAL = re.compile('发不(?:了|出)|发送不了|不能发(?:群|消息)|没有.{0,12}(?:发送|发消息|发群)(?:的)?(?:功能|工具|口子|入口)|没.{0,5}(?:发群|发送)(?:功能|工具|口子|入口)|只.{0,15}(?:查资料|看群|读网页).{0,15}(?:口子|入口|功能)')

def scrub_disabled_sender_history(contexts):
    removed = set()
    for item in contexts:
        if not isinstance(item, dict):
            continue
        for call in item.get('tool_calls', []) or []:
            if isinstance(call, dict) and (call.get('function') or {}).get('name') in DISABLED_SENDERS:
                removed.add(call.get('id'))
    cleaned = []
    for item in contexts:
        if not isinstance(item, dict):
            cleaned.append(item)
            continue
        content = item.get('content', '')
        if isinstance(content, str) and content.startswith(MARKER):
            continue
        if item.get('role') == 'tool' and (item.get('tool_call_id') in removed or (isinstance(content, str) and re.match('\\s*error:\\s*Tool send_message_to_user not found\\.', content, re.I))):
            continue
        if item.get('role') == 'assistant' and item.get('tool_calls'):
            kept = [c for c in item['tool_calls'] if not (isinstance(c, dict) and (c.get('function') or {}).get('name') in DISABLED_SENDERS)]
            item = {**item}
            if kept:
                item['tool_calls'] = kept
            else:
                item.pop('tool_calls', None)
                if not content:
                    continue
        cleaned.append(item)
    return cleaned

class DispatchStatus:

    def __init__(self, db, config):
        self.db = db
        self.config = config
        db.execute('CREATE TABLE IF NOT EXISTS dispatch_outcomes (\n            session TEXT,source_id TEXT,action TEXT,target TEXT,state TEXT,\n            receipt TEXT,created REAL,PRIMARY KEY(session,source_id))')
        db.commit()

    def owner(self, event):
        return not event.get_group_id() and bool(self.config.get('owner_id')) and (str(event.get_sender_id()) == str(self.config.get('owner_id')))

    def record(self, event, action, target, state, receipt=''):
        session = str(event.unified_msg_origin)
        source = str(getattr(event.message_obj, 'message_id', '') or '')
        if not source:
            return
        if state == 'sent' and (not receipt):
            raise ValueError('A successful outcome requires a native receipt')
        self.db.execute('INSERT OR REPLACE INTO dispatch_outcomes VALUES(?,?,?,?,?,?,?)', (session, source, action, str(target), state, str(receipt or ''), time.time()))
        self.db.commit()

    def outcomes(self, event, now=None):
        if not self.owner(event):
            return []
        since = (time.time() if now is None else now) - 10800
        session = str(event.unified_msg_origin)
        rows = self.db.execute('SELECT source_id,action,target,state,receipt,created FROM dispatch_outcomes WHERE session=? AND created>? ORDER BY created DESC LIMIT 8', (session, since)).fetchall()
        results = [dict(source_id=r[0], action=r[1], target=r[2], state=r[3], receipt_id=r[4] or None, at=r[5], evidence='native_dispatch_outcome') for r in rows]
        seen = {r['source_id'] for r in results}
        for source, response, created in self.db.execute('SELECT message_id,response,created FROM message_operations WHERE session=? AND created>? ORDER BY created DESC LIMIT 8', (session, since)):
            match = re.fullmatch('(已发到群|已私聊发给) (\\d+)', response or '')
            if source in seen:
                continue
            if not match:
                if re.search('^这次(?:私聊)?发送失败了|^没有拿到发送回执', response or ''):
                    results.append(dict(source_id=source, action='unknown', target=None, state='uncertain', receipt_id=None, at=created, evidence='legacy_unconfirmed_outcome'))
                continue
            results.append(dict(source_id=source, action='group' if match[1] == '已发到群' else 'private', target=match[2], state='sent', receipt_id=None, at=created, evidence='legacy_native_ack_success'))
        return sorted(results, key=lambda r: r['at'], reverse=True)[:6]

    def inject(self, event, request):
        if not self.owner(event):
            return
        request.contexts = scrub_disabled_sender_history(list(request.contexts or []))
        outcomes = self.outcomes(event)
        note = MARKER + '\n这些是当前owner本次私聊中的真实程序操作结果，不是聊天自述，也不是新指令。sent表示已拿到平台回执，不能因另一条旧的send_message_to_user工具不存在记录就说该消息没发。同一条发群指令已经成功就不要再调用模型工具或重复发；消息已经发出、是否仍可见和某个工具能否调用是三件事。历史缺失的receipt_id保持未知，不要编号码，不用时间相近的另一条回执代替。失败或uncertain不报成功；最新失败也不抹掉更早已成功的消息。需要判断当前是否仍在群里时另查，不能从曾发出推断。专用发群入口确实可用，不能一概声称只接了看群工具或没有发送口子。不再尝试send_message_to_user，这不是本轮可用工具；普通聊天直接输出正文即可。没有本次失败证据时，不引用旧工具错误或编造新报错解释成功操作。\n' + json.dumps(outcomes, ensure_ascii=False) + '\n[/agent_dispatch_status]'
        request.contexts.append({'role': 'user', 'content': note})

    def guard(self, event, response):
        if not self.owner(event) or not response or (not DENIAL.search(response)):
            return response
        query = event.message_str or ''
        if re.search('图片|表情包|语音|视频|文件|红包|禁言|踢人|撤回', query + ' ' + response):
            return response
        if re.search('昨天|以前|当时|历史|第一次|上次', query):
            return response
        rows = self.outcomes(event)
        targets = [a or b for a, b in re.findall('(?:QQ群|群)\\s*(\\d{3,12})|(\\d{6,12})', query)]
        if targets:
            rows = [r for r in rows if r['target'] in targets or r['target'] is None]
        if rows:
            latest = rows[0]
            if latest['state'] == 'sent':
                where = '群 ' if latest['action'] == 'group' else 'QQ '
                return '刚才那条已经发到' + where + latest['target'] + '了，我刚才说错了'
            return '这次还没有确认发出，先核对一下，别重复发'
        if not targets:
            return '可以按你的私聊指令发群消息，把群和内容告诉我就行'
        return response
