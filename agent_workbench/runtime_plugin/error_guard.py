"""Suppress generated service diagnostics without hiding ordinary error discussion."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
ERROR_REPLY = re.compile('^\\s*(?:[❌⚠️]\\s*)?(?:LLM\\s*响应错误\\s*[:：]|(?:调用|请求)\\s*(?:LLM|模型|语言模型).{0,12}(?:失败|出错|错误)\\s*[:：]|All chat models failed\\s*:|(?:APIStatusError|AuthenticationError|RateLimitError|APIConnectionError|APITimeoutError)\\s*:|Traceback \\(most recent call last\\)\\s*:|error:\\s*Tool\\s+\\S+\\s+not found\\.\\s*Available tools are\\s*:)', re.I)

def text_parts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from text_parts(item)
    elif isinstance(value, dict):
        for key in ('text', 'message', 'messages', 'content', 'data'):
            if key in value:
                yield from text_parts(value[key])

def has_internal_error(value):
    return bool(ERROR_REPLY.search(''.join(text_parts(value))))
