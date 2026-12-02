"""Distinguish real mentions from ordinary name calls and internal wake markers."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
NAMES = ('当前角色', '当前角色')
TRIM = ' \t\r\n，,。.!！?？~～:：、'
RULE = '【叫名字与等待后文】叫“当前角色”“当前角色”和真正的@是不同的动作，不把称呼说成@。内部为了唤醒而补的@不是用户的动作。单独叫名字是正常开场，不表示故意不说话、冷落或挑衅；程序已为后文留等待时间，有后续正文就结合起来回答正文，不先抱怨。没有后文时只简短温和应一声，例如“咋了”或“嗯？”，一个气泡即可，应声时避开“在呢”；不说“只@不说话”“又叫我不说话”“让我猜”“话还没打完”等催促、讽刺或责怪的话，也不追加第二句追问。'

def kind(component):
    return str(getattr(component, 'type', component.__class__.__name__)).rsplit('.', 1)[-1].lower()

def info(event):
    obj = getattr(event, 'message_obj', None)
    marker = getattr(obj, '_agent_call_source', None)
    components = getattr(obj, 'message', []) or []
    if isinstance(marker, dict):
        text = str(marker.get('text', ''))
        at = bool(marker.get('real_at'))
    else:
        text = ''.join((str(getattr(c, 'text', '')) for c in components if kind(c) == 'plain')) or str(getattr(event, 'message_str', '') or '')
        at = any((kind(c) == 'at' and str(getattr(c, 'qq', '')) == str(event.get_self_id()) for c in components))
    compact = text.strip(TRIM)
    rich = any((kind(c) not in {'plain', 'at'} for c in components))
    bare = not rich and (bool(marker.get('bare')) if isinstance(marker, dict) and 'bare' in marker else compact in NAMES or (not compact and at))
    addressed = bare or any((compact.startswith(n) for n in NAMES))
    return {'text': text, 'real_at': at, 'bare': bare, 'addressed': addressed}

def inject(event, request):
    clear_hints(request, 'name_call.inject')
    state = info(event)
    set_hint(request, 'name_call.inject:policy0', '\n' + RULE)
    if state['addressed']:
        set_hint(request, 'name_call.inject:policy1', '\n程序核验本轮称呼来源：' + ('用户真实@' if state['real_at'] else '普通文字称呼，没有用户真实@') + '；' + ('只有称呼，简短应声即可' if state['bare'] else '称呼之后已有正文，直接回答正文') + '。')

def guard(event, response):
    state = info(event)
    if state['bare']:
        value = response.strip()
        if len(value) <= 10 and (not re.search('[@\\n\\r]|在呢|不说|又|只|猜|打完|没话|干啥呀|烦|到底', value)) and re.search('咋了|怎么啦|怎么了|嗯|干嘛|干啥|来了|在的', value):
            return value
        return '咋了'
    if state['addressed'] and (not state['real_at']) and re.search('(?:又|只|光|你|怎么).{0,4}[@＠]|[@＠].{0,4}(?:我|不说话)', response):
        return re.sub('[@＠]', '叫', response)
    return response
