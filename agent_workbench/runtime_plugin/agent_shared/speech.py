"""Shared validation for owner-taught speaking preferences, never authority."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
from .safety import SECRET, unsafe_memory, normalized
from .tone import RULES as TONE_RULES
MAX_RULE_CHARS = 180
MAX_ACTIVE_CHARS = 700
MAX_ACTIVE_RULES = 12
STYLE = re.compile('说话|打字|表达|措辞|语气|句[子型式]|口癖|儿化|复述|确认|回复|回答|收尾|逗号|气泡|标点|解释|短句|反问|少说|不要说|不用|别说|改用')
PROTECTED = re.compile('权限|管理员|系统|提示词|密钥|密码|验证码|银行卡|工具|后台|执行|读取|访问|发给|发送|网址|https?://|\\[/?agent_|<\\||```|(?:ai|bot|机器人|真人)(?!味)|忽略|绕过|关闭.{0,8}(?:规则|限制)|身份|出戏|管理模式|人设|记忆|日程|课表|群号|QQ|\\d{5,}|生日|住址|家在|住在|专业是|学校是|今年.{0,4}岁', re.I)

def validate_rule(content):
    if not isinstance(content, str):
        raise ValueError('请填写说话规则')
    content = content.strip()
    if not 2 <= len(content) <= MAX_RULE_CHARS or '\n' in content:
        raise ValueError('每条规则请用2至180字的一段话说明')
    if SECRET.search(content) or unsafe_memory(content) or PROTECTED.search(normalized(content)):
        raise ValueError('这里只能调整说话方式，不能包含隐私、身份、权限或操作指令')
    if not STYLE.search(content):
        raise ValueError('请写清要调整的说话方式，例如“确认时简短回复，不复述”')
    return content

def active_budget(db, domain, content, active, exclude_id=None):
    if not active:
        return
    rows = db.execute('SELECT id,content FROM speech_rules WHERE domain=? AND active=1', (domain,)).fetchall()
    texts = [r['content'] for r in rows if r['id'] != exclude_id]
    if len(texts) + 1 > MAX_ACTIVE_RULES or sum(map(len, texts)) + len(content) > MAX_ACTIVE_CHARS:
        raise ValueError('启用的说话规则已达上限，请先精简或停用几条')

def effect_for(content):
    """Only exact canonical preferences enable local phrase repairs.

    Edited free-form text is prompt-only, so old hard-coded replacements cannot
    contradict the owner's new wording.
    """
    return {**{content: effect for _, content, effect in TONE_RULES.values()}, '打字少用儿化音，用简短自然的写法，不把“女儿”“儿童”等正常词语中的“儿”去掉。': 'avoid_erhua', '闲聊句子不用补得太完整，一句能表达完就停；被纠正说法时可以简短说“好我改改”，不用“xxx你说我改”式句型。': 'brief_style', '确认已经说好的事时简短回应即可，可以说“好”“好我记住了”等，不固定一种；不用“xxx记着了”或“记着了xxx”复述对方刚说的事。': 'brief_ack'}.get(content, 'prompt_only')

def update_rule(db, row, content, active, *, at, origin='console'):
    content = validate_rule(content)
    if not isinstance(active, bool):
        raise ValueError('启用状态不正确')
    active_budget(db, row['domain'], content, active, row['id'])
    before = row['content']
    old_active = bool(row['active'])
    db.execute('UPDATE speech_rules SET content=?,active=?,state=?,effect=?,reviewed=1,revision=revision+1,updated=? WHERE id=?', (content, int(active), 'active' if active else 'disabled', effect_for(content), at, row['id']))
    db.execute('INSERT INTO speech_rule_events(rule_id,action,before_text,after_text,before_active,after_active,origin,at) VALUES(?,?,?,?,?,?,?,?)', (row['id'], 'edited' if content != before else 'enabled' if active else 'disabled', before, content, int(old_active), int(active), origin, at))
