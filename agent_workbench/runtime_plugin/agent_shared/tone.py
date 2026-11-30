"""Owner-reviewable conversational tone repairs; no inference or new facts."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
PLAIN = '说话直接自然，不用“这话/这事/这句，我……”式郑重表态，不把普通回应写成承诺、算账或守候。停用“这话我记下了”“这话我认”“这事我心里有数”“这笔账我记着”“睡吧我守着”等近似表达。可以简短肯定、否定或表达情绪，不固定替换成同一句。'
DIRECT = '回复不用审问、故作深沉的反问和评论分量的收尾。停用“你这话是在问别人还是问自己”“这话你自己信吗”“这话说得不轻/有点重”“这个问题我先不接”“我听着你往下讲”等近似说法；想追问、拒绝或表达不满就直接说，保留原意。引用原文、台词分析和实际对账不按口癖改写。'
RULES = {'plain_reactions': ('回应直接，不装深沉', PLAIN, 'plain_reactions'), 'direct_questions': ('直接追问和拒绝，不审问', DIRECT, 'direct_questions')}
S = '[\\s，,、：:—-]*'
END = '(?=$|[\\s，,。！？!?；;：:～~]|但|不过|只是)'
CLAIM = '(?:你)?这(?:句(?:话)?|话)'
QUESTION = '(?:你)?这(?:个)?问题'
PROTECTED = re.compile('```[\\s\\S]*?```|`[^`\\n]+`|“[^”]*”|「[^」]*」|『[^』]*』|"[^"\\n]*"|https?://[^\\s<>]+')
META = re.compile('禁用(?:表达|句式|口癖)|不要说|不用说|别说|示例|原话|台词|引用|措辞规则|表达方式')
ACCOUNTING = re.compile('账单|账本|账目|记账|对账|报销|发票|金额|借款|\\d+(?:\\.\\d+)?\\s*(?:元|块|日元|美元)|[¥￥$]\\s*\\d')

def rule(pattern, replacement, *, accounting=False):
    return (re.compile(pattern), replacement, accounting)
PATTERNS = {'plain_reactions': [rule('(?:你)?(?:睡吧|去睡吧|先睡吧|快睡吧)' + S + '(?:有)?我(?:在这[儿里]?)?' + S + '守着(?:你)?' + END, '晚安'), rule('我(?:在这[儿里]?)?' + S + '守着(?:你)?' + S + '(?:你)?(?:睡吧|去睡吧|先睡吧)' + END, '晚安'), rule(CLAIM + S + '我' + S + '(?:先|就)?(?:记下(?:来)?了|记住了|记着(?:了|呢)?|收下了|收到了|接住了|接下了|放在心上了)' + END, '好'), rule(CLAIM + S + '我' + S + '(?:认了|认下了|认账了|认)' + END, '你说得对'), rule('(?:这(?:件)?事|这个问题)' + S + '我' + S + '(?:心里)?(?:有数|有底|门[儿]?清)' + END, '我知道'), rule('这(?:一)?笔账' + S + '我' + S + '(?:给你|先)?记着(?:呢|了)?' + END, '我还记得', accounting=True), rule('(?:你这份|这份|你的)' + S + '(?:情绪|委屈)' + S + '我' + S + '接住了' + END, '我在听')], 'direct_questions': [rule(CLAIM + S + '(?:是)?(?:在)?问别人' + S + '还是(?:在)?问(?:你)?自己' + '[？?]?', '你想问什么'), rule(CLAIM + S + '(?:你)?自己(?:真的)?信吗' + '[？?]?', '你认真的吗'), rule(CLAIM + S + '说得(?:不轻|有分量)' + END, '我知道了'), rule(CLAIM + S + '(?:说得)?(?:有点|有些|太|挺)(?:重|伤人)了?' + END, '这么说有点过分'), rule('(?:' + QUESTION + '|' + CLAIM + ')' + S + '我' + S + '(?:先|暂时)?不接(?:了)?' + END, '这个我不想回答'), rule('我听着' + S + '你(?:接着|往下|继续)?(?:讲|说)' + END, '你接着说'), rule('你(?:接着|往下|继续)?(?:讲|说)' + S + '我听着' + END, '你接着说')]}

def active_effects(db, domain=None):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='speech_rules'").fetchone():
        return set()
    if domain is None:
        domains = list(db.execute('SELECT DISTINCT domain FROM speech_rules WHERE active=1'))
        if len(domains) != 1:
            return set()
        domain = domains[0][0]
    return {r[0] for r in db.execute('SELECT effect FROM speech_rules WHERE domain=? AND active=1', (domain,))} & PATTERNS.keys()

def rewrite_part(text, effects):
    if META.search(text):
        return text
    for effect in sorted(effects):
        for pattern, replacement, accounting in PATTERNS.get(effect, []):
            if accounting and ACCOUNTING.search(text):
                continue
            text = pattern.sub(replacement, text)
    return text

def clean_tone(text, effects, *, source_quote=False):
    if not text or not effects or source_quote:
        return text
    pieces = []
    start = 0
    for match in PROTECTED.finditer(text):
        pieces.append(rewrite_part(text[start:match.start()], effects))
        pieces.append(match[0])
        start = match.end()
    pieces.append(rewrite_part(text[start:], effects))
    return ''.join(pieces)

def blocked_style(text, effects):
    return any((pattern.search(text) for effect in effects for pattern, _, _ in PATTERNS.get(effect, [])))
