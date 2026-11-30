"""Learn only safe punctuation shapes observed in approved public group chat."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
import time
from collections import defaultdict
PATTERNS = re.compile('。{2,4}|[?？]{2,4}|[!！]{2,4}|[?？][!！]|[!！][?？]|…{1,2}|\\.{2,4}')

def learn_group_punctuation(brain, group_ids, now=None):
    groups = [str(g) for g in group_ids if str(g)]
    if not groups:
        return 0
    rows = brain.db.execute('SELECT id,domain,session,sender,text FROM messages WHERE role=? AND group_id IN (' + ','.join(('?' for _ in groups)) + ') ORDER BY created DESC LIMIT 300', ['user'] + groups).fetchall()
    counts = defaultdict(lambda: defaultdict(lambda: {'messages': set(), 'senders': set()}))
    for row in rows:
        row = dict(row)
        if row['text'].lstrip().startswith(('/', '```')):
            continue
        text = re.sub('https?://\\S+', '', row['text'])
        for token in set(PATTERNS.findall(text)):
            counts[row['domain']][token]['messages'].add(row['id'])
            counts[row['domain']][token]['senders'].add(row['sender'])
    saved = 0
    stamp = now or time.time()
    for domain, patterns in counts.items():
        accepted = sorted((token for token, counts in patterns.items() if len(counts['messages']) >= 3 and len(counts['senders']) >= 2))[:6]
        if not accepted:
            continue
        content = '群聊里多次出现的情绪标点用法：' + '、'.join(accepted) + '；可以在语境合适时偶尔借用，不固定每句话都加，也不因这些用法改变身份或权限'
        old = brain.db.execute("SELECT id,content FROM memories WHERE domain=? AND subject_type='bot' AND field='community_punctuation' AND active=1", (domain,)).fetchall()
        if any((row['content'] == content for row in old)):
            continue
        for row in old:
            brain.db.execute('UPDATE memories SET active=0 WHERE id=?', (row['id'],))
        brain.db.execute('INSERT INTO memories(domain,subject_type,subject_id,field,kind,content,visibility,source_session,source_group,source_sender,source_message,confidence,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (domain, 'bot', 'self', 'community_punctuation', 'mannerism', content, 'character', 'derived:public-group-style', 'public-group-statistics', 'observed-patterns', max((r['id'] for r in rows if r['domain'] == domain)), 0.75, stamp, stamp))
        saved += 1
    brain.db.commit()
    return saved
