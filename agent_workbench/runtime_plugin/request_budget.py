"""Bound the outgoing model request while leaving native conversation storage intact."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
import re
from .token_count import Tokenizer
try:
    from .context_packing import RECENT_RESERVE, RECENT_TURNS, compact_message, deduplicate_system, reduce_auxiliary
except ImportError:
    from context_packing import RECENT_RESERVE, RECENT_TURNS, compact_message, deduplicate_system, reduce_auxiliary
try:
    from .usage_meter import USAGE_SOURCE
except ImportError:
    from usage_meter import USAGE_SOURCE
CURRENT_SCOPE = ContextVar('agent_model_budget', default=None)
INPUT_LIMIT = 32000
TURN_LIMIT = {'chat': 64000, 'extended': 128000}
TURN_CALLS = {'chat': 2, 'extended': 5}
OUTPUT_LIMIT = {'chat': 1536, 'extended': 3072}
RESEARCH = re.compile('帮我查|查一下|查下|查查|自己去查|搜一下|搜搜|帮我搜|去搜|搜索|联网|查资料|看群(?:消息|聊)?|群里.{0,5}在聊|核实(?:一下)?|(?:看|读|打开)(?:一下|下)?(?:这个|这篇|这条)?(?:网页|链接)|https?://')
ACTION_TOOLS = {'prepare_owner_group_message', 'reply_owner_group_topic', 'save_own_day_activity'}
BUDGET_REPLY = '这轮内容有点多，分开说一下？'
CALL_LIMIT_REPLY = '这轮还没查完 我先停一下'

@dataclass
class TurnBudget:
    scope: str
    mode: str
    calls: int = 0
    spent: int = 0
    category: str = ''
    query: str = ''
    refusal: str = ''
    focus_query: str = ''

def reported_total(response, fallback):
    usage = getattr(response, 'usage', None)
    total = getattr(usage, 'total', None)
    return total if isinstance(total, int) and total > 0 else fallback
HISTORY_TURNS = {'group': 18, 'private': 24}
CASUAL_TURNS = {'group': 12, 'private': 16}
CASUAL_INPUT_LIMIT = {'group': 20000, 'private': 24000}
PUBLIC_TOOLS = {'web_search_anysearch', 'read_public_page', 'search_moegirl'}
TOOL_TEXT_TARGETS = {'web_search_anysearch': 2200, 'read_public_page': 5000, 'search_moegirl': 2800}
CURRENT_CONTEXT = re.compile('^\\[(?:agent_|group_chat|group_context)', re.I)
PAGE = re.compile('^\\[agent_public_page\\]\\s*(.*?)\\s*\\[/agent_public_page\\]$', re.S)
log = logging.getLogger(__name__)

def text_of(content):
    if isinstance(content, str):
        return content
    return ''.join((str(p.get('text') or '') for p in content or () if isinstance(p, dict) and p.get('type') == 'text'))

def historical_message(message):
    if message.get('role') in {'tool', 'system', 'developer'} or message.get('tool_calls'):
        return None
    content = message.get('content')
    if CURRENT_CONTEXT.match(text_of(content)):
        return None
    copy = dict(message)
    if isinstance(content, list):
        copy['content'] = [part if part.get('type') == 'text' else {'type': 'text', 'text': '[历史附件]'} for part in content if isinstance(part, dict)]
    if 'reasoning_content' in copy:
        copy['reasoning_content'] = ''
    return copy if copy.get('content') else None

class RequestBudget:

    def __init__(self, allowed, tokenizer_file, ledger=None, scoped=False):
        self.allowed = allowed
        self.scoped = scoped
        self.stopped = False
        self.ledger = ledger
        self.tokenizer = Tokenizer.from_file(str(tokenizer_file))
        self.hooks = []

    def count(self, text):
        return len(self.tokenizer.encode(str(text), add_special_tokens=False).ids)

    def shorten(self, text, limit):
        ids = self.tokenizer.encode(text, add_special_tokens=False)
        if len(ids.ids) <= limit:
            return text
        end = ids.offsets[max(0, limit - 1)][1]
        return text[:end].rstrip() + '…'

    def message_cost(self, message):
        content = message.get('content')
        if isinstance(content, list):
            attachments = sum((1 for item in content if isinstance(item, dict) and item.get('type') != 'text'))
        else:
            attachments = 0
        return 12 + self.count(text_of(content)) + attachments * setting('model.image_tokens_per_image', 4096) + self.count(message.get('reasoning_content') or '') + (self.count(json.dumps(message['tool_calls'], ensure_ascii=False)) if message.get('tool_calls') else 0)

    @staticmethod
    def query_terms(query):
        value = str(query or '').lower()
        found = set(re.findall('[a-z0-9_-]{3,}', value))
        for part in re.findall('[\\u3400-\\u9fff]+', value):
            found.update((part[i:i + 2] for i in range(len(part) - 1)))
        return found - {'帮我', '查一', '一下', '看看', '什么', '怎么', '资料', '告诉', '这个', '那个'}

    def evidence_excerpt(self, text, query, limit):
        if self.count(text) <= limit:
            return text
        words = self.query_terms(query)
        spans = [text[i:i + 1000] for i in range(0, len(text), 1000)]
        score = lambda i: sum((word in spans[i].lower() for word in words))
        ranked = sorted(range(len(spans)), key=lambda i: (score(i), -i), reverse=True)
        best = ranked[0]
        selected = []
        used = 0
        order = list(dict.fromkeys([best, *ranked[:4], max(0, best - 1), min(len(spans) - 1, best + 1), 0]))
        for i in order:
            remaining = limit - used - 30
            if remaining < 100:
                break
            piece = self.shorten(spans[i], remaining)
            selected.append((i, piece))
            used += self.count(piece) + 10
        return '\n\n[…原文片段间省略…]\n\n'.join((piece for _, piece in sorted(selected)))

    def compact_tool(self, text, name, query):
        target = TOOL_TEXT_TARGETS.get(name, 2200)
        if not isinstance(text, str) or self.count(text) <= target:
            return text
        match = PAGE.match(text) if name == 'read_public_page' else None
        try:
            data = json.loads(match[1] if match else text)
        except (ValueError, TypeError):
            return self.evidence_excerpt(text, query, target)
        if not isinstance(data, dict):
            return self.evidence_excerpt(text, query, target)
        if name == 'read_public_page':
            body = data.get('content')
            if isinstance(body, str):
                data['content'] = self.evidence_excerpt(body, query, max(800, target - 300))
                data['truncated'] = True
        elif isinstance(data.get('results'), list):
            data['results'] = data['results'][:6]
            for row in data['results']:
                if not isinstance(row, dict):
                    continue
                for field in ('snippet', 'content', 'description', 'summary'):
                    if isinstance(row.get(field), str):
                        row[field] = self.evidence_excerpt(row[field], query, 600)
                points = row.get('knowledge_points')
                if isinstance(points, list):
                    row['knowledge_points'] = [self.shorten(p, 250) for p in points[:5] if isinstance(p, str)]
        compact = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
        while self.count(compact) > target:
            rows = data.get('results') if isinstance(data.get('results'), list) else [data]
            strings = [(self.count(r[k]), r, k) for r in rows if isinstance(r, dict) for k in ('snippet', 'content', 'description', 'summary') if isinstance(r.get(k), str) and self.count(r[k]) > 120]
            if strings:
                size, row, key = max(strings, key=lambda x: x[0])
                row[key] = self.evidence_excerpt(row[key], query, max(100, int(size * 0.7)))
            elif len(rows) > 1 and isinstance(data.get('results'), list):
                words = self.query_terms(query)
                index = min(range(len(rows)), key=lambda i: (sum((w in json.dumps(rows[i], ensure_ascii=False).lower() for w in words)), -i))
                data['results'].pop(index)
            else:
                break
            compact = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
        return '[agent_public_page]\n' + compact + '\n[/agent_public_page]' if match else compact

    def bound(self, messages, tools, scope, limit=INPUT_LIMIT, turns=None, query=None, focus_query=None):
        """Reserve real recent exchanges before adding optional injected data."""
        if not messages:
            return messages
        explicit = str(query or '').strip()

        def current_match(m):
            content = m.get('content')
            return bool(explicit) and (text_of(content).strip() == explicit or (isinstance(content, list) and any((isinstance(p, dict) and p.get('type') == 'text' and (str(p.get('text', '')).strip() == explicit) for p in content))))
        last_user = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get('role') == 'user' and current_match(messages[i])), None)
        if last_user is None:
            last_user = next((i for i in range(len(messages) - 1, -1, -1) if messages[i].get('role') == 'user' and (not CURRENT_CONTEXT.match(text_of(messages[i].get('content'))))), None)
        if last_user is None:
            return messages
        first_current = last_user
        while first_current > 0 and messages[first_current - 1].get('role') == 'user' and CURRENT_CONTEXT.match(text_of(messages[first_current - 1].get('content'))):
            first_current -= 1
        prefix = deduplicate_system([m for m in messages[:first_current] if m.get('role') in {'system', 'developer'}])
        current = [dict(m) for m in messages[first_current:]]
        query = str(focus_query or explicit or text_of(messages[last_user].get('content')))
        calls = {c.get('id'): c.get('function', {}).get('name') for m in current for c in m.get('tool_calls') or () if isinstance(c, dict)}
        for m in current:
            if m.get('role') == 'tool' and calls.get(m.get('tool_call_id')) in PUBLIC_TOOLS:
                m['content'] = self.compact_tool(m.get('content'), calls[m['tool_call_id']], query)
        history = []
        turn = []
        for old in messages[:first_current]:
            msg = historical_message(old)
            if not msg:
                continue
            if msg.get('role') == 'user':
                if turn:
                    history.append(turn)
                turn = []
            if msg.get('role') == 'user' or turn:
                turn.append(msg)
        if turn:
            history.append(turn)
        previous = max(0, (turns if turns is not None else HISTORY_TURNS[scope]) - 1)
        history = history[-previous:] if previous else []
        recent = []
        spent = 0
        for entries in reversed(history[-RECENT_TURNS:]):
            extra = sum(map(self.message_cost, entries))
            if spent + extra > RECENT_RESERVE:
                break
            recent.insert(0, entries)
            spent += extra
        immutable = {len(prefix) + last_user - first_current}
        protected = [m if i in immutable or m.get('role') not in {'system', 'developer', 'user'} else compact_message(m, query) for i, m in enumerate(prefix + current)]
        schema_cost = self.count(json.dumps(tools.get_func_desc_openai_style(), ensure_ascii=False)) if tools else self.count('[]')

        def cost(items):
            return sum(map(self.message_cost, items)) + 256 + schema_cost
        desired = max(0, limit - spent)
        immutable |= {i for i, m in enumerate(protected) if m.get('role') not in {'system', 'developer', 'user'}}
        if cost(protected) > desired:
            protected = reduce_auxiliary(protected, query, desired, cost, immutable)
        leading = protected[:len(prefix)]
        tail = protected[len(prefix):]
        kept = list(recent)
        while kept and cost(leading + [m for group in kept for m in group] + tail) > limit:
            kept.pop(0)
        if recent and (not kept) and (cost(protected) > limit):
            log.log(logging.INFO if limit < INPUT_LIMIT else logging.WARNING, 'Agent context exceeds packing target: scope=%s estimate=%d target=%d', scope, cost(protected), limit)
        remaining_history = history[:-len(recent)] if recent else history
        if len(kept) == len(recent):
            for entries in reversed(remaining_history):
                trial = leading + [m for group in [entries] + kept for m in group] + tail
                if cost(trial) > limit:
                    break
                kept.insert(0, entries)
        result = leading + [m for group in kept for m in group] + tail
        self.last_pack = {'scope': scope, 'input_estimate': cost(result), 'input_target': limit, 'recent_turns': min(len(kept), RECENT_TURNS), 'history_turns': len(kept), 'reserved_recent_tokens': spent, 'irreducible_overflow': cost(result) > limit}
        log.info('[AgentContextBudget] scope=%s input=%d target=%d history_turns=%d recent_reserve=%d', scope, cost(result), limit, len(kept), spent)
        return result

    def estimate(self, messages, tools):
        schema = tools.get_func_desc_openai_style() if tools else []
        return sum(map(self.message_cost, messages)) + self.count(json.dumps(schema, ensure_ascii=False)) + 256

    def prepare_call(self, payload, tools, turn):
        if not turn or payload.get('model') != model_name():
            return (payload, None)
        turn.refusal = ''
        current_tools = []
        if turn.calls:
            for message in reversed(payload['messages']):
                if message.get('role') == 'user':
                    break
                current_tools.extend((call.get('function', {}).get('name') for call in message.get('tool_calls') or ()))
        if any((name in PUBLIC_TOOLS or name in ACTION_TOOLS or name == 'read_group_context' for name in current_tools)) or any((tool.name in ACTION_TOOLS for tool in getattr(tools, 'tools', ()))):
            turn.mode = 'extended'
        if turn.mode == 'chat' and (not turn.calls) and any((t.name in PUBLIC_TOOLS for t in getattr(tools, 'tools', ()))) and (self.estimate(payload['messages'], tools) > CASUAL_INPUT_LIMIT[turn.scope]):
            turn.mode = 'extended'
        mode = turn.mode
        if turn.calls >= TURN_CALLS[mode]:
            turn.refusal = 'call_limit'
            log.warning('[AgentBudgetReject] reason=call_limit scope=%s calls=%d', turn.scope, turn.calls)
            return (None, None)
        remaining = TURN_LIMIT[mode] - turn.spent
        output = min(OUTPUT_LIMIT[mode], payload.get('max_tokens') or OUTPUT_LIMIT[mode])
        input_target = INPUT_LIMIT if mode == 'extended' else CASUAL_INPUT_LIMIT[turn.scope]
        history_turns = HISTORY_TURNS[turn.scope] if mode == 'extended' else CASUAL_TURNS[turn.scope]
        bounded = self.bound(payload['messages'], tools, turn.scope, max(0, min(input_target, remaining - output)), history_turns, query=turn.query, focus_query=turn.focus_query)
        estimated = self.estimate(bounded, tools)
        hard_input = min(INPUT_LIMIT, max(0, remaining - output))
        if estimated > input_target and hard_input > input_target:
            bounded = self.bound(payload['messages'], tools, turn.scope, hard_input, history_turns, query=turn.query, focus_query=turn.focus_query)
            estimated = self.estimate(bounded, tools)
        if estimated > hard_input or estimated + output > remaining:
            turn.refusal = 'input_or_turn_cap'
            log.warning('[AgentBudgetReject] reason=input_or_turn_cap scope=%s estimate=%d absolute_cap=%d remaining=%d', turn.scope, estimated, hard_input, remaining)
            return (None, None)
        turn.calls += 1
        result = {**payload, 'messages': bounded, 'max_tokens': output}
        if turn.calls == 1 and any((t.name == 'save_own_day_activity' for t in getattr(tools, 'tools', ()))) and any((m.get('role') == 'system' and '[agent_save_required]' in text_of(m.get('content')) for m in bounded)):
            result['tool_choice'] = {'type': 'function', 'function': {'name': 'save_own_day_activity'}}
        if turn.calls == 1 and any((t.name == 'choose_bilibili_browsing' for t in getattr(tools, 'tools', ()))) and any((m.get('role') == 'system' and '[agent_bilibili_invitation]' in text_of(m.get('content')) for m in bounded)):
            result['tool_choice'] = {'type': 'function', 'function': {'name': 'choose_bilibili_browsing'}}
            result['thinking'] = {'type': 'disabled'}
            log.info('[AgentBilibiliInvitation] choice_request_non_thinking')
        final_reserve = min(INPUT_LIMIT, max(estimated, CASUAL_INPUT_LIMIT[turn.scope])) + OUTPUT_LIMIT[mode]
        if tools and (turn.calls == TURN_CALLS[mode] or remaining - estimated - output < final_reserve):
            result['tool_choice'] = 'none'
            turn.finalizing_reason = 'call_limit' if turn.calls == TURN_CALLS[mode] else 'reserve_final_answer'
        return (result, estimated + output)

    def install(self):
        from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
        from astrbot.core.provider.sources.openai_source import ProviderOpenAIOfficial
        from astrbot.core.provider.entities import LLMResponse
        original_iter = ToolLoopAgentRunner._iter_llm_responses

        async def iterate(runner, *args, **kwargs):
            event = getattr(runner.run_context.context, 'event', None)
            turn = None
            if event and not self.stopped and self.allowed(event):
                turn = getattr(event, '_agent_turn_budget', None)
                if turn is None:
                    scope = 'group' if event.get_group_id() else 'private'
                    intent = str(event.message_str or '')
                    focus = getattr(event, '_agent_reply_focus', None)
                    focus_query = str(focus.get('text') or '') if isinstance(focus, dict) else ''
                    extra = getattr(event, 'get_extra', lambda key: None)
                    category = 'recovery_reply' if extra('agent_recovery_context') else 'proactive_reply' if extra('self_initiated_reply') or extra('_betterchat_proactive') else 'main_' + scope
                    turn = event._agent_turn_budget = TurnBudget(scope, 'extended' if RESEARCH.search(focus_query or intent) else 'chat', category=category, query=intent, focus_query=focus_query)
            source = original_iter(runner, *args, **kwargs)
            try:
                while True:
                    token = CURRENT_SCOPE.set(turn)
                    try:
                        item = await anext(source)
                    except StopAsyncIteration:
                        break
                    finally:
                        CURRENT_SCOPE.reset(token)
                    yield item
            finally:
                await source.aclose()

        def record(turn, model, response):
            if self.ledger and model == model_name():
                category = USAGE_SOURCE.get() or (turn.category if turn else '') or 'background_other'
                self.ledger.record(category, model, response)
        original_query = ProviderOpenAIOfficial._query

        async def query(provider, payloads, tools, **kwargs):
            if self.stopped or (self.scoped and not (USAGE_SOURCE.get() or CURRENT_SCOPE.get())):
                return await original_query(provider,payloads,tools,**kwargs)
            turn = None if USAGE_SOURCE.get() else CURRENT_SCOPE.get()
            wire, reserved = self.prepare_call(payloads, tools, turn)
            if wire is None:
                return LLMResponse('assistant', completion_text=CALL_LIMIT_REPLY if turn and turn.refusal == 'call_limit' else BUDGET_REPLY)
            model = wire.get('model', '')
            response = None
            try:
                if reserved is not None:
                    kwargs = {**kwargs, 'request_max_retries': 1}
                response = await original_query(provider, wire, tools, **kwargs)
                return response
            finally:
                if reserved is not None:
                    turn.spent += reported_total(response, reserved)
                record(turn, model, response)
        original_stream = ProviderOpenAIOfficial._query_stream

        async def stream(provider, payloads, tools, **kwargs):
            if self.stopped or (self.scoped and not (USAGE_SOURCE.get() or CURRENT_SCOPE.get())):
                async for chunk in original_stream(provider,payloads,tools,**kwargs):yield chunk
                return
            turn = None if USAGE_SOURCE.get() else CURRENT_SCOPE.get()
            wire, reserved = self.prepare_call(payloads, tools, turn)
            if wire is None:
                yield LLMResponse('assistant', completion_text=CALL_LIMIT_REPLY if turn and turn.refusal == 'call_limit' else BUDGET_REPLY)
                return
            model = wire.get('model', '')
            response = None
            if reserved is not None:
                kwargs = {**kwargs, 'request_max_retries': 1}
            try:
                async for chunk in original_stream(provider, wire, tools, **kwargs):
                    if getattr(chunk, 'usage', None) is not None:
                        response = chunk
                    yield chunk
            finally:
                if reserved is not None:
                    turn.spent += reported_total(response, reserved)
                record(turn, model, response)
        for cls, name, old, new in ((ToolLoopAgentRunner, '_iter_llm_responses', original_iter, iterate), (ProviderOpenAIOfficial, '_query', original_query, query), (ProviderOpenAIOfficial, '_query_stream', original_stream, stream)):
            setattr(cls, name, new)
            self.hooks.append((cls, name, old, new))
        log.info('[AgentBudgetRecovery] correctness-first packing ready; absolute input=%d, tool continuation/final-answer allowance=%d', INPUT_LIMIT, TURN_CALLS['extended'])

    def stop(self):
        self.stopped=True
        for cls, name, old, new in reversed(self.hooks):
            if getattr(cls, name) is new:
                setattr(cls, name, old)
        self.hooks.clear()
