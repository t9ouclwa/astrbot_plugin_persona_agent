"""AI-selected public search destinations, without a fixed encyclopedia source."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import ipaddress, re
from urllib.parse import urlsplit
from .agent_shared.safety import unsafe_memory, SECRET, normalized
RETIRED = ('moegirl.org.cn', 'moegirl.uk')

def allowed_source(url):
    try:
        from .public_page import public_url
        value = public_url(url)
        host = (urlsplit(value).hostname or '').lower()
        return not any((host == d or host.endswith('.' + d) for d in RETIRED))
    except (ValueError, TypeError):
        return False

def public_host(value):
    if not isinstance(value, str) or not re.fullmatch('(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\\.)+[a-zA-Z]{2,24}', value):
        return ''
    value = value.lower()
    try:
        ipaddress.ip_address(value)
        return ''
    except ValueError:
        pass
    return value if allowed_source('https://' + value + '/') else ''

def search_plan(plan, topic):
    """Return bounded validated requests, retaining old plans as a safe fallback."""
    rows = plan.get('searches', plan.get('queries', []))
    out = []
    for row in rows[:3] if isinstance(rows, list) else []:
        row = {'query': row} if isinstance(row, str) else row
        if not isinstance(row, dict):
            continue
        query = row.get('query')
        where = row.get('where', 'web')
        language = row.get('language', 'zh-CN')
        if not isinstance(query, str) or not 2 <= len(query) <= 140 or normalized(topic) not in normalized(query):
            continue
        if unsafe_memory(query) or SECRET.search(query) or re.search('QQ|群友|私聊|主人|密码|密钥|账号|https?://|@|\\d{5,}|[\\r\\n]', query, re.I):
            continue
        if where not in {'web', 'bilibili', 'academic', 'code', 'image'} or language not in {'zh-CN', 'en', 'ja'}:
            continue
        if re.search('site:|moegirl|萌娘', query, re.I):
            continue
        host = public_host(row.get('site', '')) if row.get('site') else ''
        if row.get('site') and (not host):
            continue
        if where == 'bilibili':
            host = 'bilibili.com'
        if host:
            query += ' site:' + host
        options = {}
        if where in {'academic', 'code', 'image'}:
            options['tag'] = {'academic': 'academic.search', 'code': 'code.doc', 'image': 'resource.image'}[where]
        if language != 'zh-CN':
            options.update(language=language, zone='global')
        if not any((q == query and o == options for q, o in out)):
            out.append((query, options))
    return out or [(topic + ' 具体特点 原因 例子', {})]
