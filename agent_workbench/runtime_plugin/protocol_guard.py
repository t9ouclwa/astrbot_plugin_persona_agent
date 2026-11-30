"""Recognize serialized internal calls; never parse or execute their arguments."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
PROTOCOL = re.compile('(?:<|&lt;)\\s*/?\\s*(?:[|｜¦]\\s*)*DSML\\b|(?:<|&lt;)\\s*/?\\s*(?:tool_calls?|function_calls?)(?:\\s|>|&gt;|$)|\\[TOOL_CALLS\\]|(?:^|\\n)\\s*[（(]\\s*(?:发一条|發一條|发两条|发送一条|Stop output)\\s*[）)]', re.I)

def has_internal_protocol(value):
    """Also detect tags split across adjacent text components."""

    def text_parts(item):
        if isinstance(item, str):
            yield item
        elif isinstance(item, (list, tuple)):
            for part in item:
                yield from text_parts(part)
        elif isinstance(item, dict):
            for key in ['text', 'message', 'messages', 'content', 'data']:
                if key in item:
                    yield from text_parts(item[key])
    return bool(PROTOCOL.search(''.join(text_parts(value))))
