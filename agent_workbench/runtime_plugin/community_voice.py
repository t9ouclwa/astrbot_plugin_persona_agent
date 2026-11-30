"""Share aggregate language patterns without sharing chat content."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from collections import Counter, defaultdict
import re
import time
from .agent_shared.safety import SECRET, unsafe_memory
from .memory import PRIVACY_REQUEST, PRIVATE_SHARING_BLOCK
REACTIONS = {'surprise': ('啊？', '真的假的', '啊这', '不是吧', '啥'), 'positive': ('可以啊', '好耶', '好诶', '嘿嘿', '好欸', '好好好'), 'agreement': ('行吧', '好吧', '也是', '确实', '有道理')}
ENDINGS = ('呗', '嘛', '哎', '啦', '欸', '呀', '诶', '捏', '喔')
CASUAL_WORDS = ('啥', '咋', '咋了', '搁这', '整不会了', '我服了')
PUNCTUATION = ('。。', '？？', '？！', '！？', '……')
HAS_CHINESE = re.compile('[\\u3400-\\u9fff]')
TAIL = re.compile('[\\s。！？!?…，,～~]+$')
NON_CHAT = re.compile('https?://|\\[CQ:|\\x60{3}|群聊的聊天记录|^(?:[/!！]|[「“『>])')
CASUAL_HINT = '闲聊接具体的话题，也可以附和、关心或打趣，不要求每句有新信息。按语境说自己的反应或在意的细节，不把对方整句话再点评一遍，不为凑第二句而重复。'
WEEK = 7 * 86400

def summarize(rows, *, owner_private=False):
    seen = set()
    counts = Counter()
    speakers = defaultdict(set)
    occasions = defaultdict(set)
    lengths = []
    pauses = 0
    for row in rows:
        text = str(row['text']).strip()
        sender = str(row['sender'])
        minute = int(row['created']) // 60
        observation = (sender, text, minute) if owner_private else (sender, text)
        if not text or len(text) > 80 or '\n' in text or (not HAS_CHINESE.search(text)) or (sender == str(row['domain']).split(':', 1)[-1]) or re.search('(?:bot|机器人)', str(row['name']), re.I) or NON_CHAT.search(text) or SECRET.search(text) or PRIVACY_REQUEST.search(text) or unsafe_memory(text) or (owner_private and PRIVATE_SHARING_BLOCK.search(text)) or (observation in seen):
            continue
        seen.add(observation)
        lengths.append(len(text))
        pauses += bool(re.search('[，,；;]', text))
        stripped = TAIL.sub('', text)
        matches = [*(('ending', word) for word in ENDINGS if stripped.endswith(word)), *(('punctuation', word) for word in PUNCTUATION if text.endswith(word)), *(('colloquial', word) for word in CASUAL_WORDS if word in stripped), *((kind, word) for kind, words in REACTIONS.items() for word in words if stripped == TAIL.sub('', word) and ('？' not in word or '？' in text or '?' in text))]
        for key in matches:
            counts[key] += 1
            speakers[key].add(sender)
            occasions[key].add(minute)
    learned = {}
    for (kind, word), count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        if count >= 2 and (len(occasions[kind, word]) >= 2 if owner_private else len(speakers[kind, word]) >= 2):
            learned.setdefault(kind, []).append(word)
    return {'samples': len(lengths), 'short': sum((n <= 15 for n in lengths)) * 2 >= len(lengths), 'few_commas': pauses * 4 <= len(lengths), 'learned': learned}

class CommunityVoice:

    def __init__(self, db):
        self.db = db
        self.cache = {}
        self.growth = None

    def profile(self, domain, groups, now=None, *, owner=''):
        groups = tuple(sorted({str(group) for group in groups if group}))
        owner = str(owner or '')
        now = time.time() if now is None else now
        key = (domain, groups, owner)
        cached = self.cache.get(key)
        if cached and now < cached[0] + 300:
            return cached[1]
        group_rows = ()
        if groups:
            marks = ','.join(('?' for _ in groups))
            group_rows = self.db.execute(f'SELECT domain,sender,name,text,created FROM messages WHERE domain=? AND role=? AND created BETWEEN ? AND ? AND group_id IN ({marks}) ORDER BY created DESC,id DESC LIMIT 600', (domain, 'user', now - WEEK, now, *groups))
        profile = summarize(group_rows)
        profile['owner_learned'] = {}
        if owner:
            scope = ':FriendMessage:' + owner
            private_rows = self.db.execute("SELECT domain,sender,name,text,created FROM messages WHERE domain=? AND role=? AND sender=? AND group_id='' AND substr(session,-?)=? AND created BETWEEN ? AND ? ORDER BY created DESC,id DESC LIMIT 240", (domain, 'user', owner, len(scope), scope, now - WEEK, now))
            profile['owner_learned'] = summarize(private_rows, owner_private=True)['learned']
        self.cache[key] = (now, profile)
        if self.growth:
            self.growth.import_style(domain, profile, now)
        return profile

    def hint(self, domain, groups, *, owner='', excluded=()):
        profile = self.profile(domain, groups, owner=owner)
        parts = [CASUAL_HINT]
        if profile['samples'] >= 20 and profile['short'] and profile['few_commas']:
            parts.append('群里常用短句和少逗号的节奏。')
        categories = ('surprise', 'positive', 'agreement', 'colloquial', 'ending', 'punctuation')

        def pick(learned):
            return [word for k in categories if (word := next((v for v in learned.get(k, ()) if v not in excluded), None))]
        public = pick(profile['learned'])
        private = pick(profile['owner_learned'])
        growing = self.growth.styles(domain) if self.growth else []
        blocked = self.growth.blocked_styles() if self.growth else set()
        candidates = [w for w in dict.fromkeys(growing + private[:2] + public + private[2:]) if w not in blocked and w not in excluded][:4]
        if candidates:
            parts.append('合适时偶尔借一种口语写法（' + '、'.join(candidates) + '），不配额、不连用。')
        return ''.join(parts)
