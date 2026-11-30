"""One ordered policy pipeline, independent of host hook priority numbers."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import logging
import re
from .followup import is_one_shot
from .owner_transparency import verified_owner_private, actual_owner_question
from .name_resume import ACK as NAME_ACK
from .name_call import info as name_call_info, kind as component_kind
from .message_control import TAROT_GROUP, TAROT_COMMAND
try:
    from .memory import SETTING
    from .topic_style import guard_topic_reply, guard_role_identity, can_leave_role
    from .name_call import guard as guard_name_call
    from .casual_self_reference import guard_casual_self, avoid_stock_intro
    from .protocol_guard import has_internal_protocol
    from .error_guard import has_internal_error
    from .typo_style import with_typo
    from .knowledge_grounding import guard as guard_knowledge_sources
except ImportError:
    from memory import SETTING
    from topic_style import guard_topic_reply, guard_role_identity, can_leave_role
    from name_call import guard as guard_name_call
    from casual_self_reference import guard_casual_self, avoid_stock_intro
    from protocol_guard import has_internal_protocol
    from error_guard import has_internal_error
    from typo_style import with_typo
    from knowledge_grounding import guard as guard_knowledge_sources
_CHAT_CLAUSE = '[\\u3400-\\u9fff？！!?…～~ ]'
_CHAT_PAUSE = re.compile(f'(?P<head>{_CHAT_CLAUSE}{{3,32}})[，,][ ]*(?P<tail>(?:那(?:得|我|你|就|还|咱|要|也|不)|(?:人家|我|大家|他们|你)(?:都|就|还|也)){_CHAT_CLAUSE}{{1,34}})')
_DEPENDENT_START = re.compile('^(?:如果|要是|假如|一旦|只有|只要|除非|因为|既然|等到|当)')

def split_chat_pauses(text: str) -> str:
    """Recover clear colloquial pauses in a short generated reply."""
    lines = text.split('\n')
    budget = 5 - sum((bool(line.strip()) for line in lines))
    if budget <= 0:
        return text
    result = []
    for line in lines:
        match = _CHAT_PAUSE.fullmatch(line.strip()) if budget else None
        if match is None or _DEPENDENT_START.match(match['head']):
            result.append(line)
            continue
        result.extend((match['head'].strip(), match['tail']))
        budget -= 1
    return '\n'.join(result)
_AGREED_TIME = re.compile('(?:(凌晨|早上|上午|中午|下午|晚上|今晚)\\s*)?([0-2]?[0-9]|[零一二两三四五六七八九十]{1,3})(?:点(?:(半|[0-5]?[0-9])分?)?|:([0-5][0-9]))')
_ACCEPT = re.compile('^(?:okay|ok|好(?:的|啊|呀)?|行(?:啊|呀)?|可以|没问题|嗯嗯)[，,。！!\\s]*', re.I)
_PROPOSAL = re.compile('定|约|就.{0,14}(?:过来|去|问|聊|碰面)')
_CHANGED = re.compile('[?？]|改成|改到|改用|换成|推迟|提前|要不|确定吗|几点|不行|没空|对了|另外|但是|不过|如果|要是|前提|除非|顺便|还要|记得|(?:吗|嘛|呢)[。！!\\s]*$')
_RETURN_LATER = re.compile('^(?:我)?(?:就)?(?:来|去|到时|到时候|再来|再去|再问|在|过来|见|碰面|问你)')
_SETTLED = re.compile('^(?:好[，,\\s]+|行[，,\\s]+)?(?:那就|就这么|就这样|说定了|按(?:刚才|之前|原来|说好))')
_REFERENCE = re.compile('(?:那)?(?:就(?:这么|这样)(?:办|做|来|定)?|就这么说定了|说定了|(?:就)?按(?:刚才|之前|原来)?(?:商量好|说好|商量|说|定好|定)的(?:来|办|做)?)')
_UNSETTLED = re.compile('[？?]|要不|或者|不一定|没定|还没定|(?:吗|嘛|呢)[。！!\\s]*$')
_EDGE = '，,。.!！～~ \n'
_ACKNOWLEDGMENTS = ('好', 'OK')

def time_key(match):
    part, hour, minute, clock = match.groups()
    digits = '零一二三四五六七八九'
    hour = hour.replace('两', '二')
    if hour.isdigit():
        hour = int(hour)
    elif '十' in hour:
        a, b = hour.split('十', 1)
        hour = (digits.index(a) if a else 1) * 10 + (digits.index(b) if b else 0) if len(a) <= 1 and len(b) <= 1 and (not a or a in digits) and (not b or b in digits) else -1
    else:
        hour = digits.index(hour) if hour in digits else -1
    return (part, hour if hour <= 23 else -1, 30 if minute == '半' else int(minute or clock or 0))

def _same_time(rest, previous):
    old_times = list(_AGREED_TIME.finditer(previous))
    if len(old_times) != 1 or not _PROPOSAL.search(previous):
        return False
    if not rest:
        return True
    time = _AGREED_TIME.match(rest)
    if not time or len(list(_AGREED_TIME.finditer(rest))) != 1:
        return False
    old_part, old_hour, old_minute = time_key(old_times[0])
    part, hour, minute = time_key(time)
    if old_hour < 0 or (old_hour, old_minute) != (hour, minute) or (part and old_part and (part != old_part)):
        return False
    tail = rest[time.end():].lstrip('，, ')
    return not tail or bool(_RETURN_LATER.match(tail) and (not re.search('[，,。；;\\n]', tail)))

def _selection(text):
    return re.sub('^那?就|(?:吧|啦)$', '', re.sub('\\s+', '', text.strip(_EDGE))).strip(_EDGE)

def _same_plan(rest, previous):
    if not _SETTLED.match(previous):
        return False
    if not rest or _REFERENCE.fullmatch(rest):
        return True
    selected = _selection(rest)
    return len(selected) >= 3 and selected == _selection(previous)

def _has_acknowledgment(text):
    text = text.strip(_EDGE)
    return bool(_ACCEPT.match(text) or _REFERENCE.fullmatch(text))

def settled_confirmation(query, recent_replies):
    query = query.strip()
    if len(query) > 52 or _CHANGED.search(query) or (not recent_replies):
        return False
    prefix = _ACCEPT.match(query)
    rest = query[prefix.end():].strip(_EDGE) if prefix else query.strip(_EDGE)
    if not prefix and (not _REFERENCE.fullmatch(rest)):
        return False
    previous = str(recent_replies[0]).strip()
    if _UNSETTLED.search(previous):
        return False
    return _same_plan(rest, previous) or bool(prefix and _same_time(rest, previous))

def short_acknowledgment(query, reply, recent_replies):
    candidate = reply.strip(_EDGE)
    if candidate.upper() == 'OK':
        return 'OK'
    if candidate == '好':
        return candidate
    previous_ack = next((item for text in recent_replies if (item := str(text).strip(_EDGE)) in _ACKNOWLEDGMENTS), None)
    if previous_ack is not None:
        return '好' if previous_ack == 'OK' else 'OK'
    return '好' if query.lstrip().lower().startswith('ok') else 'OK'
_NAME_CONFLICT = re.compile('(?:笑死[，,。！!\\s]+)?(?:冲突|撞名|重名)了吧[。！？?!～~\\s]*')
_REPEATED_NAME_CONFLICT = re.compile('(?P<reaction>还真是|确实|是哦|真的诶)[，,。！!\\s]+(?P<name>[\\u3400-\\u9fffA-Za-z0-9·]{2,12})\\s*(?:这|这个)(?:名儿|名字|昵称|称呼)(?:早就|早|已经|本来就)(?:有(?:人|主)了|有人(?:在)?用(?:了|过了)?)[。！!～~\\s]*')

def trim_repeated_reaction(query, reply, recent_replies):
    """Keep the reaction when the rest only spells out the known name conflict."""
    match = _REPEATED_NAME_CONFLICT.fullmatch(reply.strip())
    if match and _NAME_CONFLICT.fullmatch(query.strip()):
        if any((match['name'] in str(previous) for previous in recent_replies[:2])):
            return match['reaction']
    return reply
_CHAT_BREAK = re.compile('[，,。]')
_TAROT_RESULT = re.compile('抽到(?:了什么|了)|抽出了')
_TAROT_EXPLANATION = re.compile('正位|逆位')
_TAROT_CLAIM = re.compile('牌也抽了|我(?:自己)?(?:已经|刚|刚刚)?抽了(?:这张|一张|牌)|它不认我的字|总该认我的字')

def group_reply_guard(event, query, text, previous_replies):
    if not getattr(event, 'get_group_id', lambda: '')():
        return text
    parts = getattr(event.message_obj, 'message', []) or []
    at = {str(getattr(part, 'qq', '')) for part in parts if component_kind(part) == 'at'}
    if not at:
        at = set(re.findall('@[^()\\n]{1,36}\\((\\d{5,12})\\)', query))
    info = name_call_info(event)
    addressed = info['real_at'] or info['addressed']
    if at and str(event.get_self_id()) not in at and (not addressed):
        return ''
    if str(event.get_group_id()) != TAROT_GROUP:
        return text
    if not addressed and _TAROT_RESULT.search(query) and _TAROT_EXPLANATION.search(query):
        return ''
    if TAROT_COMMAND in text:
        return ''
    if _TAROT_CLAIM.search(text) and any((TAROT_COMMAND in line or '抽牌' in line or '塔罗' in line for line in [query, *previous_replies])):
        return ''
    return text

def split_long_chat(text):
    """Split clear short clauses when a plain chat line was written as a paragraph."""
    result = []
    for line in text.split('\n'):
        if is_one_shot(line) or len(line) < 24 or _DEPENDENT_START.match(line):
            result.append(line)
            continue
        if re.fullmatch('[㐀-鿿\\s，,。！？?!…～~]+', line):
            parts = [part.strip() for part in _CHAT_BREAK.split(line)]
            parts = [part for part in parts if part]
            if len(parts) >= 2 and all((len(part) >= 4 for part in parts)):
                result.extend(parts)
                continue
        result.append(line)
    return '\n'.join(result)

class ReplyPipeline:
    ORDER = ('safety', 'identity', 'character', 'name_call', 'topic', 'self_wording', 'dispatch_receipt', 'timetable', 'day_plan', 'life', 'continuity', 'cleanup')

    def __init__(self, plugin, cleaner=lambda text: text):
        self.plugin = plugin
        self.cleaner = cleaner

    def key(self, event):
        return (str(event.unified_msg_origin), str(getattr(event.message_obj, 'message_id', '')))

    def facts(self, event, text, domain, query, history, management):
        p = self.plugin
        if not (p.owner_private(event) and SETTING.search(query)):
            if getattr(p.character, 'guard_activity', None):
                text = p.character.guard_activity(domain, text, query, event)
            text = p.character.guard_text(domain, text, query)
        if not management:
            text = p.message_control.status.guard(event, text)
        text = p.timetable.guard(domain, text, query, history)
        if getattr(p, 'self_plan', None):
            text = p.self_plan.guard(event, text)
        text = p.day_plan_edit.guard(event, text)
        if not management:
            text = p.life.guard(domain, text, query)
            text = p.continuity.guard(domain, text, query)
            if getattr(p.life, 'commitments', None):
                text = p.life.commitments.guard(domain, text, query)
        return text

    def process(self, event, text, *, delivery=False):
        try:
            return self._process(event, text, delivery=delivery)
        except Exception as exc:
            event._agent_reply_validation = {'state': 'failed', 'reason': type(exc).__name__}
            logging.getLogger(__name__).warning('Reply validation failed (%s); output withheld without exposing content', type(exc).__name__)
            return ''

    def _process(self, event, text, *, delivery=False):
        p = self.plugin
        query = str(event.message_str or '')
        if has_internal_protocol(text) or has_internal_error(text):
            return ''
        domain, _, _, _ = p.identity(event)
        history = p.topic_history(event)
        owner_private = verified_owner_private(event, p.config.get('owner_id', ''))
        management = can_leave_role(query, event.get_sender_id(), p.config.get('owner_id', '')) or actual_owner_question(event, p.config.get('owner_id', ''))
        cache = getattr(event, '_agent_pipeline_result', None)
        cached = bool(delivery and isinstance(cache, dict) and (cache.get('key') == self.key(event)) and (cache.get('text') == text))
        if cached:
            text = self.facts(event, text, domain, query, history, management)
        else:
            if not owner_private:
                text = guard_role_identity(query, text, sender=event.get_sender_id(), owner=p.config.get('owner_id', ''))
            if not (p.owner_private(event) and SETTING.search(query)):
                if getattr(p.character, 'guard_activity', None):
                    text = p.character.guard_activity(domain, text, query, event)
                text = p.character.guard_text(domain, text, query)
            if not management:
                if getattr(event, '_agent_name_resume', None):
                    if NAME_ACK.fullmatch(text.strip()):
                        return ''
                else:
                    text = guard_name_call(event, text)
            if not p.owner_private(event):
                text = guard_topic_reply(query, text, history, recent_replies=p.topic_previous_replies(event))
            if not management:
                if not owner_private:
                    text = guard_casual_self(query, text)
                text = p.message_control.status.guard(event, text)
            text = p.timetable.guard(domain, text, query, history)
            if getattr(p, 'self_plan', None):
                text = p.self_plan.guard(event, text)
            text = p.day_plan_edit.guard(event, text)
            if not management:
                text = p.life.guard(domain, text, query)
                text = p.continuity.guard(domain, text, query)
                if getattr(p.life, 'commitments', None):
                    text = p.life.commitments.guard(domain, text, query)
        from .bilibili_recall import guard_capability
        text = guard_capability(event, text, p.config.get('owner_id', ''))
        text = guard_knowledge_sources(event, text)
        preferences = getattr(p, 'style_preferences', None)
        if preferences and callable(getattr(preferences, 'clean_tone', None)):
            text = preferences.clean_tone(text, source_quote=bool(getattr(event, '_agent_source_quote_rendered', False)))
        if not management:
            text = avoid_stock_intro(text)
            if preferences:
                if p.owner_private(event):
                    text = preferences.guard_claim(query, text, quoted=bool(p.message_control.reply_component(event)))
                text = preferences.clean(text, source_quote=bool(getattr(event, '_agent_source_quote_rendered', False)))
        if not management and (not cached) and _has_acknowledgment(query) and _has_acknowledgment(text):
            recent_replies = p.topic_previous_replies(event)
            if not _CHANGED.search(text) and settled_confirmation(query, recent_replies):
                text = short_acknowledgment(query, text, recent_replies)
        if not management and (not cached) and _NAME_CONFLICT.fullmatch(query.strip()):
            text = trim_repeated_reaction(query, text, p.topic_previous_replies(event))
        if not management and (not cached) and text:
            recent = p.topic_previous_replies(event) if _TAROT_CLAIM.search(text) else []
            text = group_reply_guard(event, query, text, recent)
        text = self.cleaner(text)
        from .experience_grounding import guard as guard_experience
        text = guard_experience(event, text)
        if not management and (not getattr(event, '_agent_source_quote_rendered', False)):
            text = split_chat_pauses(text)
            if not getattr(getattr(event, '_agent_followup', None), 'used_tool', False):
                text = split_long_chat(text)
        if has_internal_protocol(text) or has_internal_error(text):
            text = ''
        event._agent_pipeline_result = {'key': self.key(event), 'text': text}
        return text

    def response(self, event, response):
        if not self.plugin.allowed(event) or getattr(response, 'is_chunk', False):
            return
        raw = getattr(response, 'completion_text', '') or ''
        if not raw or getattr(response, 'role', '') == 'err':
            return
        raw = self.plugin.followup.first(event, raw)
        if not raw:
            response.completion_text = ''
            return
        final = self.process(event, raw)
        response.completion_text = final
        try:
            self.plugin.reply_delivery.draft(event, raw, final)
        except Exception:
            logging.getLogger(__name__).warning('Reply draft audit unavailable; only native receipts may create chat history')

    def decorate(self, event, result, Plain):
        if not self.plugin.allowed(event) or not result:
            return
        original = '\n'.join((c.text for c in result.chain if isinstance(c, Plain)))
        if has_internal_protocol(original) or has_internal_error(original):
            result.chain[:] = []
            event.stop_event()
            return
        if not result.is_model_result():
            return
        text = self.process(event, original, delivery=True)
        if not self.plugin.followup.active(event) and (not getattr(event, '_agent_typo_processed', False)):
            event._agent_typo_processed = True
            if result.chain and all((isinstance(c, Plain) for c in result.chain)) and (not getattr(event, '_agent_source_quote_rendered', False)):
                text = with_typo(text, float(self.plugin.config.get('typo_probability', 0.02)))
        if text != original:
            result.chain[:] = [c for c in result.chain if not isinstance(c, Plain)] + [Plain(text)] if text else []
