"""Small, source-revalidated public conversations for a private daily diary.

A confirmed delivery proves a conversation, never the truth of its claims.
Private transcripts, unconfirmed drafts and deleted messages are excluded.
"""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
from .safety import SECRET, unsafe_memory

def safe_text(value, limit=360):
    value = str(value or '')
    if SECRET.search(value) or unsafe_memory(value):
        return ''
    if re.search('别告诉|不要告诉|别公开|保密|隐私|私事|手机号|住址|身份证', value):
        return ''
    value = re.sub('\\[CQ:[^\\]]*\\]|<at\\b[^>]*>.*?</at>', '', value, flags=re.I | re.S)
    value = re.sub('https?://\\S+|@\\S+|\\d{6,}', '', value)
    value = re.sub('\\s+', ' ', value).strip()
    return value[:limit]

def conversation(db, domain, start, end, ident):
    """Reconstruct one attempt from still-present human and native receipt rows."""
    row = db.execute('SELECT rowid AS cursor,* FROM reply_attempts WHERE rowid=? AND domain=?', (ident, domain)).fetchone()
    if not row:
        return None
    deliveries = db.execute('SELECT receipt,source_id,text,at FROM reply_deliveries\n        WHERE attempt_id=? AND domain=? AND session=? AND at>=? AND at<? ORDER BY at,rowid', (row['id'], domain, row['session'], start, end)).fetchall()
    if not deliveries:
        return None
    has_targets = bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='reply_receipt_targets' AND type='table'").fetchone())
    human = []
    bot = []
    seen = set()
    for d in deliveries:
        target = None
        if has_targets:
            target = db.execute('SELECT target_id FROM reply_receipt_targets WHERE domain=? AND session=? AND receipt_id=?', (domain, row['session'], d['receipt'])).fetchone()
        mid = target[0] if target else d['source_id']
        source = db.execute("SELECT text,group_id,created FROM messages\n            WHERE domain=? AND session=? AND message_id=? AND role='user' ", (domain, row['session'], mid)).fetchone()
        if not source or not source['group_id'] or (not start <= source['created'] <= d['at']):
            continue
        a, b = (safe_text(source['text'], 220), safe_text(d['text'], 320))
        if not a or not b:
            continue
        if mid not in seen:
            human.append(a)
            seen.add(mid)
        if b not in bot:
            bot.append(b)
    if not human or not bot:
        return None
    text = '对方说：' + ' / '.join(human)[:260] + '\n我实际回复：' + ' / '.join(bot)[:420]
    return {'id': 'c:' + str(ident), 'kind': 'conversation', 'title': '当天群聊片段', 'text': text, 'at': deliveries[0]['at'], 'revision': None}

def conversations(db, domain, start, end, limit=4):
    has = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {'messages', 'reply_attempts', 'reply_deliveries'} <= has:
        return []
    candidates = []
    for part in range(4):
        lo = start + (end - start) * part / 4
        hi = start + (end - start) * (part + 1) / 4
        candidates.extend(db.execute('SELECT a.rowid AS cursor,MIN(d.at) AS at FROM reply_attempts a\n            JOIN reply_deliveries d ON d.attempt_id=a.id AND d.domain=a.domain AND d.session=a.session\n            WHERE a.domain=? AND d.at>=? AND d.at<? GROUP BY a.id ORDER BY at DESC LIMIT 25', (domain, lo, hi)).fetchall())
    selected = []
    seen = set()
    for row in candidates:
        source = conversation(db, domain, start, end, row['cursor'])
        if not source:
            continue
        signature = re.sub('\\W', '', source['text'])[:90]
        if signature in seen:
            continue
        seen.add(signature)
        selected.append(source)
    if len(selected) <= limit:
        return selected
    selected.sort(key=lambda s: s['at'])
    return [selected[round(i * (len(selected) - 1) / (limit - 1))] for i in range(limit)]
