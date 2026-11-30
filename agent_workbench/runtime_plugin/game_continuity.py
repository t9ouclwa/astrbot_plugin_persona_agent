"""Evidence-bounded fictional game continuity, never a real gameplay log."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
import time
from datetime import datetime
from zoneinfo import ZoneInfo
try:
    from .agent_shared.safety import unsafe_memory
except ImportError:
    from agent_shared.safety import unsafe_memory
INTEREST = re.compile('兴趣|感兴趣|爱好|喜欢.{0,6}(?:什么|啥)|最近.{0,8}(?:话题|关注|想聊)|想聊.{0,6}(?:什么|啥)')
GAMES = {}
NAMES = {name: re.compile(pattern, re.I) for name, pattern in GAMES.items()}
OTHER = re.compile('^\\s*(?:你|他|她|别人|群友)|如果|假如|比如|曾经|当时|以前|那时候|上次那段|[“「]')
UNSAFE = re.compile('私聊|保密|秘密|权限|密钥|密码|验证码|群友|同学|室友|朋友|一起|推荐|安利|[0-9]{7,}')
ACTIVE = re.compile('最近(?:仍|还|又|一直)?(?:在)?(?:玩|打|种)|最近在[^，。]{0,12}(?:玩|打|种田|浇水|喂鸡)|天天|一直(?:在)?玩|平时(?:会)?玩|偶尔(?:还)?(?:会)?(?:开|玩|打)|还是.{0,5}种|种得.{0,5}上头|最近开始(?:玩|打)|刚(?:开始玩|开始打|上手)')
GAP = re.compile('(?P<amount>半年|一年半|(?:好?几|[一二三四五六七八九十百两\\d]+)(?:个)?(?:年|月|周|星期|天))(?:(?:多|左右|来|了|都|一直|有))*\\s*(?:没|没有|未)(?:再|怎么|有)?(?:动|碰|开|打开|玩|打|接触)', re.I)

def names(text):
    return {name for name, aliases in setting('role.topic_aliases', {}).items() if any((alias.casefold() in str(text).casefold() for alias in [name, *aliases]))}

def duration_days(amount):
    if amount == '半年':
        return 180
    if amount == '一年半':
        return 545
    match = re.fullmatch('(好?几|[一二三四五六七八九十百两\\d]+)(?:个)?(年|月|周|星期|天)', amount)
    if not match:
        return None
    n, unit = match.groups()
    if '几' in n:
        n = 2
    elif n.isdigit():
        n = int(n)
    elif n == '两':
        n = 2
    elif n == '百':
        n = 100
    elif '十' in n:
        a, b = n.split('十', 1)
        digits = '零一二三四五六七八九'
        n = (digits.index(a) if a else 1) * 10 + (digits.index(b) if b else 0)
    else:
        n = '零一二三四五六七八九'.find(n)
    return n * {'年': 365, '月': 30, '周': 7, '星期': 7, '天': 1}[unit] if n > 0 else None

class GameContinuity:

    def __init__(self, db):
        self.db = db

    def anchors(self, domain, now=None):
        stamp = time.time() if now is None else now
        result = {}
        rows = self.db.execute('SELECT text,created,evidence FROM character_journal WHERE domain=? AND active=1 AND created<=? ORDER BY created DESC,id DESC LIMIT 1000', (domain, stamp + 5)).fetchall()
        for row in rows:
            text = str(row['text'])
            if unsafe_memory(text) or UNSAFE.search(text) or OTHER.search(text):
                continue
            if re.search('打算|准备|想|要不要|或者|计划|\\?|？|没玩过|没打过|攻略|实况|直播|搜索|剧情|研究|了解', text):
                continue
            for name in names(text):
                clauses = [c for c in re.split('[，,。；;\\n]', text) if NAMES[name].search(c)]
                if not any((ACTIVE.search(c) and (not re.search('不玩|没玩|没碰|长草|没动', c)) for c in clauses)):
                    continue
                prior = result.get(name)
                verified = row['evidence'] == 'owner_verified_screenshot'
                candidate = {'game': name, 'reported_at': float(row['created']), 'owner_confirmed': verified}
                if prior is None or (verified, row['created']) > (prior['owner_confirmed'], prior['reported_at']):
                    result[name] = candidate
        return result

    def hint(self, domain, query, now=None):
        requested = names(query)
        if not requested:
            return []
        anchors = self.anchors(domain, now)
        chosen = [v for k, v in anchors.items() if not requested or k in requested]
        chosen.sort(key=lambda x: (x['owner_confirmed'], x['reported_at']), reverse=True)
        return [{'game': x['game'], 'saved_setting': '历史角色自述，不代表现在仍在玩', 'reported_date': datetime.fromtimestamp(x['reported_at'], calendar_zone()).date().isoformat(), 'basis': 'owner已确认的角色记录' if x['owner_confirmed'] else '已保存角色自述，不是实际游玩证明'} for x in chosen[:3]]

    def contradictions(self, domain, text, query='', referent=(), now=None):
        stamp = time.time() if now is None else now
        anchors = self.anchors(domain, stamp)
        current = names(query) or set(referent)
        bad = []
        for i, line in enumerate(str(text).splitlines()):
            explicit = names(line)
            if explicit:
                current = explicit
            if OTHER.search(line) or len(current) != 1 or re.search('旧存档|老存档|那个档|旧号|小号|另一个存档', line):
                continue
            game = next(iter(current))
            anchor = anchors.get(game)
            if not anchor:
                continue
            for gap in GAP.finditer(line):
                if re.match('(?:过|一下)?(?:作业|功课|论文|课程|钢琴|日语)', line[gap.end():].lstrip()):
                    continue
                days = duration_days(gap['amount'])
                if days is not None and days >= 30 and (stamp - anchor['reported_at'] < (days - 14) * 86400):
                    bad.append(i)
                    break
        return (bad, current)

    def guard(self, domain, text, query='', event=None, now=None):
        previous = getattr(event, '_agent_game_referents', ()) if event is not None else ()
        bad, current = self.contradictions(domain, text, query, previous, now)
        if event is not None:
            event._agent_game_referents = current
        if not bad:
            return text
        return '\n'.join((line for i, line in enumerate(text.splitlines()) if i not in bad)).strip()
