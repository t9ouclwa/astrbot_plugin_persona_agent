"""Bound source quotations to actual retained public excerpts, not model prose."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json, re
try:
    from .agent_shared.safety import unsafe_memory, SECRET
except ImportError:
    from agent_shared.safety import unsafe_memory, SECRET
POLICY = '【公开知识事实与来源边界】\n回答角色、作品、历史和专业知识时，严格区分资料明确记载、自己的理解、尚不确定。资料没写性格、动机、关系或经历，就不能凭外貌、名字、声优、其他角色或刻板印象补成设定；不知道就说没查到，需要时继续查。用户未要求推测时不主动脑补；明确要求分析时用“我猜/我的理解”，不能称作官方或确定事实，也不保存为已学知识。\n来源只是搜索摘要，就不能说读过官方正文；萌娘百科是社区百科，不自动等于官方。声称换用日语搜索、访问官网、读到某页之前必须有实际工具结果，不能编检索过程。旧assistant自述不是来源证据。\n被问出处或要求复制原文时，只引用实际提供的来源文字并保留限定；没有原文就说没有，不拼接不同角色资料、不将中文翻译伪装日文原句、不编页码、网址或引号内原文。普通回答可以概括，但不能在概括里增添未被支持的具体事实。知识记录只归纳可靠来源明确包含的内容，不将自己的推测或此前回答循环存成知识。'
ASK = re.compile('原文|原句|出处|来源|从哪.{0,5}(?:看|查)|哪.{0,4}(?:网站|网页)|复制给我|抄给我')
CLAIM = re.compile('原文|原句|抄来|复制.{0,6}(?:这|如下)|摘录|官网.{0,6}(?:写|说)')

def clean(value):
    return re.sub('\\s+', ' ', str(value)).strip()

def attach(event, rows):
    old = list(getattr(event, '_agent_public_source_excerpts', []) or [])
    for row in rows:
        if not isinstance(row, dict):
            continue
        url = str(row.get('url', ''))
        text = str(row.get('excerpt', ''))[:1800]
        if not url.startswith('https://') or not text or unsafe_memory(text) or SECRET.search(text):
            continue
        item = {'title': str(row.get('title', ''))[:160], 'url': url, 'excerpt': text, 'kind': str(row.get('kind', 'source_excerpt'))}
        if item not in old:
            old.append(item)
    event._agent_public_source_excerpts = old[-8:]

def prepare(event, request, db, topic):
    clear_hints(request, 'knowledge_grounding.prepare')
    event._agent_public_source_excerpts = []
    event._agent_source_quote_rendered = False
    set_hint(request, 'knowledge_grounding.prepare:policy0', '\n' + POLICY)
    rows = []
    for r in db.execute('SELECT title,url,snippet FROM public_media_references ORDER BY checked DESC LIMIT 80'):
        if len(r['title']) >= 2 and r['title'] in topic:
            rows.append({'title': r['title'], 'url': r['url'], 'excerpt': r['snippet'], 'kind': 'search_excerpt'})
    attach(event, rows[:4])

def capture(event, name, result):
    if name not in {'web_search_anysearch', 'read_public_page'}:
        return
    if not isinstance(result, str):
        content = getattr(result, 'content', None)
        result = ''.join((getattr(c, 'text', '') for c in content)) if content else ''
    if name == 'read_public_page':
        result = re.sub('^\\[agent_public_page\\]\\s*|\\s*\\[/agent_public_page\\]$', '', result)
    try:
        data = json.loads(result)
    except (ValueError, TypeError):
        return
    if not isinstance(data, dict):
        return
    if name == 'read_public_page':
        attach(event, [{'title': data.get('title', ''), 'url': data.get('fetched_url', ''), 'excerpt': data.get('content', ''), 'kind': 'page_excerpt'}])
    else:
        rows = data.get('results', [])
        if isinstance(rows, list):
            attach(event, [{'title': r.get('title', ''), 'url': r.get('url', ''), 'excerpt': r.get('snippet', ''), 'kind': 'search_excerpt'} for r in rows[:6] if isinstance(r, dict)])

def guard(event, text):
    query = str(getattr(event, 'message_str', ''))
    if not ASK.search(query):
        return text
    direct = bool(re.search('复制给我|抄给我|(?:原文|原句).{0,5}(?:给我|发来|是什么|是啥)', query))
    if not direct and (not CLAIM.search(text)):
        return text
    sources = getattr(event, '_agent_public_source_excerpts', None)
    if sources is None:
        return text
    if not sources:
        return '这段没有能核对的原文，先不编了'
    event._agent_source_quote_rendered = True
    out = []
    for r in sources[:2]:
        label = '搜索摘要原文' if r['kind'] == 'search_excerpt' else '页面原文节选'
        out.append(label + '：' + r['excerpt'][:220] + '\n来源：' + r['url'])
    return '\n\n'.join(out)
