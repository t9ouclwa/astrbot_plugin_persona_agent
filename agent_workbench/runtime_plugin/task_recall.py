"""Resolve vague follow-up retrieval against only the active same-chat task."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
FOLLOWUP = re.compile('还记得|记不记得|记得不|忘了吗|你忘了|刚才|之前说|前面说|那个|这个|什么来着')
REVISIT = re.compile('(?:再|重新|回头)?(?:看看|看一下|翻翻|翻一下|回顾|回想|找找|回看).{0,16}(?:我们|咱们|商量|讨论|说好|约好|聊过|之前|前面|刚才)|(?:我们|咱们).{0,8}(?:商量|讨论|说好|约好|定过|选过).{0,8}(?:啥|什么|哪|记得|回看)|(?:又|怎么|怎么又).{0,8}(?:跟|和).{0,4}(?:之前|前面|刚才).{0,6}(?:不一样|不同|对不上)|(?:之前|前面|刚才).{0,8}(?:不是这么|不是这样|不一样|说的不一样)')

def revisit_request(query):
    """A retrospective request still needs an active, same-person task below."""
    return isinstance(query, str) and len(query) <= 120 and bool(REVISIT.search(query))

def recall_query(db, domain, session, actor, query, *, now=None):
    if not (FOLLOWUP.search(query) or revisit_request(query)) or len(query) > 120:
        return None
    now = time.time() if now is None else now
    row = db.execute("SELECT * FROM working_contexts WHERE domain=? AND session=? AND actor=?\n      AND state='active' AND expires>?", (domain, session, str(actor), now)).fetchone()
    if not row:
        return None
    data = json.loads(row['data'])
    topic = data.get('task', '')
    if topic == '给当前角色设计二次元形象':
        return query + ' 二次元形象 发型 发色 瞳色 服装'
    return (query + ' ' + topic + ' ' + str(data.get('context', ''))[:100])[:180]
