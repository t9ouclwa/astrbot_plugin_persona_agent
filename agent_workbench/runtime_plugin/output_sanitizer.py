from __future__ import annotations
import re
try:
    from .protocol_guard import has_internal_protocol
except ImportError:
    from protocol_guard import has_internal_protocol
DEFAULT_MAX_CONSECUTIVE_NEWLINES = 1
CONTROL = re.compile('^(?:stop\\s+output|end\\s+(?:of\\s+)?(?:output|response)|stop\\s+generation|停止(?:输出|生成)|结束(?:输出|回复)|不再输出|(?:只|仅)?(?:发|发送)(?:一|两|二|三|四|[1-4])条(?:消息)?|(?:分|拆成?)(?:两|二|三|四|[2-4])条(?:发|发送)?|(?:发送)?第(?:一|二|三|四|[1-4])条(?:消息)?)$', re.I)
STAGE_DIRECTION = re.compile('^(?:笑|轻笑|脸红|害羞|挠头|叹气|歪头|眨眼|跺脚|叉腰|偷笑|小声(?:嘀咕|说)|内心独白|心理活动)(?:中|了|一下|地说)?$')

def clean_chat_output(text: str, max_consecutive_newlines: int=1) -> str:
    """Filter known standalone meta-text; deduplicate adjacent substantive bubbles."""
    if has_internal_protocol(text):
        return ''
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    result = []
    previous = None
    in_code = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('```'):
            in_code = not in_code
            result.append(line)
            previous = None
            continue
        if in_code:
            result.append(line)
            continue
        match = re.fullmatch('[（(\\[]\\s*(.*?)\\s*[）)\\]]', stripped)
        inner = match[1] if match else stripped
        if CONTROL.fullmatch(inner) or (match and STAGE_DIRECTION.fullmatch(inner)):
            continue
        if not stripped:
            result.append(line)
            continue
        key = re.sub('\\s+', '', stripped)
        if key == previous and len(key) >= 6:
            continue
        result.append(line)
        previous = key
    return collapse_blank_lines('\n'.join(result).strip(), max_consecutive_newlines)

def collapse_blank_lines(text: str, max_consecutive_newlines: int=DEFAULT_MAX_CONSECUTIVE_NEWLINES) -> str:
    """Collapse repeated blank lines while preserving content-line whitespace."""
    limit = max(int(max_consecutive_newlines), 0)
    normalized = text.replace('\r\n', '\n').replace('\r', '\n')
    if limit == 0:
        return re.sub('\\n+', '', normalized)
    pattern = '\\n(?:[ \\t]*\\n){' + str(limit) + ',}'
    return re.sub(pattern, '\n' * limit, normalized)
