"""Read-only checks of declared self schedule facts; never grants write access."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
TIME = re.compile('(?<!\\d)([01]?\\d|2[0-3])[:：]([0-5]\\d)(?!\\d)')
ACTIVITIES = (('activity', '游戏|机厅'), ('game', '游戏|打游戏|玩游戏'), ('movie', '电影'), ('anime', '看番|动漫|动画'), ('walk', '逛街|逛逛|出门转转'), ('reading', '读书|看书|阅读'), ('homework', '作业'), ('notes', '笔记'), ('study', '学习|自习'), ('sleep', '睡觉|睡了'), ('meal', '吃饭|晚饭|午饭|早饭'), ('phone', '手机'))
PROPOSAL = re.compile('想|打算|准备|建议|可以|要不|不如|考虑|如果|假如|比如|要不要|[？?]|吗')
PUBLIC = re.compile('航班|车次|场次|电影票|营业|比赛|直播|上映|时刻表|开场|截止')
OTHER = re.compile('^\\s*(?:你|他|她|别人|群友)|^\\s*\\d{1,2}[:：]\\d{2}\\s*(?:你|他|她|别人|群友)')

def categories(text):
    values = {k for k, p in ACTIVITIES if re.search(p, text)}
    if values & {'reading', 'homework', 'notes'}:
        values.add('study')
    if 'activity' in values:
        values.add('game')
    return values

def clauses(text):
    return re.split('[\\n。；;！!]|但是|不过', text)

def proposed(text):
    return bool(PROPOSAL.search(text))

def mismatch(text, blocks, query=''):
    """True only for a positive current-day self timetable statement contradicting data."""
    for line in clauses(text):
        if proposed(line) or OTHER.search(line) or PUBLIC.search(line + ' ' + query):
            continue
        if re.search('昨天|前天|上周|以前|明天|后天|[“「"]', line):
            continue
        if re.search('平时|通常|一般|每天|每周', line) and (not re.search('今天|今晚|这会', line)):
            continue
        matches = list(TIME.finditer(line))
        topics = categories(line)
        if not matches:
            continue
        content = TIME.sub('', line)
        if not re.search('[\\u4e00-\\u9fff]{2,}', content):
            continue
        if not (re.search('我.{0,18}\\d{1,2}[:：]', line) or re.match('^\\s*(?:那就|那我|今天|今晚|下午|早上|晚上)?\\s*\\d{1,2}[:：]', line)):
            continue
        start = int(matches[0][1]) * 60 + int(matches[0][2])
        end = int(matches[1][1]) * 60 + int(matches[1][2]) if len(matches) > 1 else start + 1
        if end <= start:
            return True
        targets = [b for b in blocks if b['start'] < end and b['end'] > start]
        if not targets or targets[0]['start'] > start or targets[-1]['end'] < end:
            return True
        for block in targets:
            actual = categories(block['label'])
            if block['label'] in line:
                continue
            if not topics and block.get('location') and (block['location'] in line):
                continue
            if not topics and '有空' in line and (block.get('kind') == 'free'):
                continue
            if not topics or not actual or (not topics.issubset(actual)):
                return True
    return False

def references_plan(text):
    return bool(TIME.search(text) and categories(text))

def pending_reply_safe(text):
    return all((proposed(c) or re.search('还没|未保存|没有保存|再核对|未确认|没改好', c) for c in re.split('[，,。；;！!\\n]|但是|不过', text) if c.strip()))
