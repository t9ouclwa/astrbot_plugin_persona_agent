"""One local topic-entry clock shared by native and scheduled group replies.

This is an opportunity gate, never an instruction to speak. Existing relevance,
silence, quotas, permissions and model budgets still apply after it passes.
"""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
import uuid
from .name_call import info
WAIT_SECONDS = 300
SHORT_FOLLOWUP_SECONDS = 180
MAX_TOPIC_GAP_SECONDS = 1800
LIMITS = {'messages': 30, 'decision_chars': 3000, 'generation_chars': 8000, 'topic_turns': 18, 'judge_messages': 20}
SWITCH = re.compile('^(?:对了[，,\\s]|话说[，,\\s]|换个话题|说点别的|另外说个|不聊这个了)')
CLOSE = re.compile('^(?:那?先这样(?:吧)?|就这样吧|不聊了|晚安|我去忙了|我先去忙了|这个话题到这)[。！!～~\\s]*$')
NOISE = re.compile('^(?:[哈呵嘻嘿嗯啊哦噢好行对是]+|[?？!！。.…~～]+|ok|OK|[\\U0001f300-\\U0001faff\\s]+)$')
FOLLOWUP = re.compile('^(?:那|这|还|然后|所以|但是|不过|可是|为啥|为什么|怎么|多少|几点|谁|哪里|确实|应该|可能|也对|不一定|没错|不是吧|真的假的)')
STOP = {'这个', '那个', '就是', '什么', '怎么', '为什么', '为啥', '不是', '可以', '应该', '现在', '今天', '感觉', '你们', '我们', '他们', '已经', '一下', '还是', '然后', '所以', '但是', '不过', '真的', '一样', '时候', '如果', '没有'}

def tokens(text):
    value = re.sub('\\[[^\\]]{0,80}\\]', ' ', str(text))[:1200].lower()
    found = set(re.findall('[a-z][a-z0-9_-]{2,}|\\d{3,}', value))
    for word in re.findall('[\\u3400-\\u9fff]+', value):
        found.update((word[i:i + 2] for i in range(len(word) - 1) if word[i:i + 2] not in STOP))
    return found

class TopicPacing:

    def __init__(self, db, allowed, clock=time.time):
        self.db = db
        self.allowed = allowed
        self.clock = clock
        db.execute('CREATE TABLE IF NOT EXISTS topic_pacing_state(\n            domain TEXT,session TEXT,state TEXT,updated REAL,PRIMARY KEY(domain,session))')
        db.commit()

    @staticmethod
    def key(event):
        return ('qq:' + str(event.get_self_id()), str(event.unified_msg_origin))

    def scoped(self, event):
        return event is not None and bool(event.get_group_id()) and self.allowed(event)

    def load(self, key):
        row = self.db.execute('SELECT state FROM topic_pacing_state WHERE domain=? AND session=?', key).fetchone()
        return json.loads(row[0]) if row else None

    def save(self, key, state):
        self.db.execute('INSERT OR REPLACE INTO topic_pacing_state VALUES(?,?,?,?)', (*key, json.dumps(state, ensure_ascii=False), self.clock()))
        self.db.commit()

    def advance(self, state, text, at):
        words = tokens(text)
        if state:
            gap = max(0, at - state['last_at'])
            shared = words & set(state['tokens'])
            lexical = bool(shared and (len(shared) >= 2 or len(shared) / max(1, min(len(words), len(state['tokens']))) >= 0.12))
            followup = gap <= SHORT_FOLLOWUP_SECONDS and len(text) <= 36 and bool(FOLLOWUP.search(text))
            same = not state['closed'] and gap <= MAX_TOPIC_GAP_SECONDS and (not SWITCH.search(text)) and (lexical or followup or bool(NOISE.fullmatch(text.strip())))
        else:
            same = False
        if not same:
            until = state['wait_until'] if state and (not state['joined']) else at + WAIT_SECONDS
            state = {'epoch': uuid.uuid4().hex, 'started': at, 'last_at': at, 'tokens': sorted(words)[:160], 'joined': False, 'wait_until': until, 'closed': False, 'source': ''}
        elif not NOISE.fullmatch(text.strip()):
            state = dict(state, last_at=at, tokens=sorted(set(state['tokens']) | words)[:160])
        if CLOSE.fullmatch(text.strip()):
            state = dict(state, closed=True, joined=False, wait_until=at + WAIT_SECONDS)
        return state

    def bootstrap(self, key, at):
        """Rebuild only from this group's recent humans and real send receipts."""
        state = None
        rows = self.db.execute('SELECT role,text,created,message_id FROM messages\n            WHERE domain=? AND session=? AND created>=? AND created<=?\n            ORDER BY created DESC,id DESC LIMIT 80', (*key, at - MAX_TOPIC_GAP_SECONDS, at)).fetchall()
        for role, text, when, source in reversed(rows):
            if role == 'user' and text.strip():
                state = self.advance(state, text, when)
                state['source'] = str(source)
            elif role == 'assistant' and state:
                receipt = self.db.execute("SELECT 1 FROM reply_deliveries\n                    WHERE domain=? AND session=? AND text<>'' AND (receipt=? OR 'sent:'||receipt=?)", (*key, str(source), str(source))).fetchone()
                if receipt and (not state['closed']):
                    state = dict(state, joined=True, last_at=max(state['last_at'], when))
        return state

    def observe(self, event):
        if not self.scoped(event):
            return
        raw = getattr(event.message_obj, 'raw_message', None)
        if not isinstance(raw, dict) or raw.get('post_type') != 'message':
            return
        if str(event.get_sender_id()) == str(event.get_self_id()):
            return
        text = str(event.message_str or '').strip()
        if not text or text.startswith(('/', '.', '记忆状态', '查看记忆', '整理记忆', '忘记记忆')):
            return
        source = str(getattr(event.message_obj, 'message_id', '') or '')
        if source in {'', '0', 'None'}:
            return
        key = self.key(event)
        at = self.clock()
        state = self.load(key) or self.bootstrap(key, at)
        seen = dict(state.get('seen', [])) if state else {}
        epoch = seen.get(source)
        if epoch is None:
            state = self.advance(state, text, at)
            state['source'] = source
            epoch = state['epoch']
            seen[source] = epoch
            state['seen'] = list(seen.items())[-64:]
            self.save(key, state)
        call = info(event)
        direct = bool(call['addressed'] or call['real_at'] or getattr(event, 'is_at_or_wake_command', False))
        event._agent_topic_scope = {'key': key, 'epoch': epoch, 'direct': direct, 'source': source}

    def check(self, event):
        if not self.scoped(event):
            return {'allowed': True, 'delayed': False}
        scope = getattr(event, '_agent_topic_scope', None)
        if not isinstance(scope, dict):
            return {'allowed': True, 'delayed': False}
        if tuple(scope['key']) != self.key(event):
            return {'allowed': False, 'delayed': False, 'reason': '话题来源不匹配。'}
        if scope['direct'] or getattr(event, '_agent_name_resume', None) or getattr(event, '_agent_topic_force', False) or event.get_extra('agent_recovery_context'):
            return {'allowed': True, 'delayed': False}
        state = self.load(self.key(event))
        if not state or scope['epoch'] != state['epoch']:
            return {'allowed': False, 'delayed': False, 'reason': '群聊已转到新话题，不发送旧话题的自动插话。'}
        if state['closed']:
            return {'allowed': False, 'delayed': False, 'reason': '话题已收尾，不自动续聊。'}
        remaining = max(0, state['wait_until'] - self.clock())
        if not state['joined'] and remaining > 0:
            return {'allowed': False, 'delayed': False, 'reason': f'新话题暂不插话，约 {int(remaining + 0.999)} 秒后再考虑。'}
        return {'allowed': True, 'delayed': not state['joined']}

    def limits(self, event):
        result = self.check(event)
        return dict(LIMITS) if result['allowed'] and result['delayed'] else {}

    def permit_send(self, unit):
        current = unit.get('current') or {}
        if current.get('kind', 'normal') not in {'normal', 'proactive'}:
            return True
        event = current.get('event')
        return self.check(event)['allowed'] if event is not None else True

    def confirm(self, unit):
        current = unit.get('current') or {}
        event = current.get('event')
        if not self.scoped(event) or not unit.get('text') or (not unit.get('attempt_id')):
            return
        row = self.db.execute('SELECT generated FROM reply_attempts WHERE id=?', (unit['attempt_id'],)).fetchone()
        if not row or not row[0]:
            return
        scope = getattr(event, '_agent_topic_scope', None)
        state = self.load(self.key(event))
        if not scope or not state or state['closed'] or (scope['epoch'] != state['epoch']):
            return
        quote = getattr(event, '_agent_quote_choice', None)
        if quote and str(quote['message_id']) != scope['source']:
            return
        self.save(self.key(event), dict(state, joined=True, last_at=max(state['last_at'], self.clock())))
