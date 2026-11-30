"""Comment capability facts and narrowly scoped correction of unsupported denials."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
COMMENT_RULE = 'B站评论区@由独立后台任务执行，不要求当前聊天有手动发评论工具；没有手动工具不等于自动评论未接入。停用批量QQ摘要不改变评论区@开关。comment_automation是当前实际状态；特别喜欢时按配置的概率选择，开启不保证每条评论，也不保证通知送达；只有实际提交回执才能说已发。沿用普通口吻，不机械汇报开关和概率。'
DENIAL = re.compile('(?:评论|艾特|@(?:你|我|主人)).{0,22}(?:做不到|做不来|办不到|不能做|没法做|搞不了|弄不了|发不了|发不出|不会|不能|没权限|没有权限|没.{0,3}(?:功能|入口))|(?:不能|无法|没法|不支持|没有).{0,10}(?:评论|艾特|@(?:你|我|主人))')
EXEMPT = re.compile('以前|过去|当时|去年|原来|曾经|不能保证|无法保证|没法保证|不保证|不一定|未必|不代表|不等于|不是不能|不是不会|并非不能|并非不会|验证码|风控|审核|评论区.{0,8}(?:关闭|禁言)|这(?:条|个)视频|手动|这轮工具|当前工具|这条聊天|登录.{0,4}(?:过期|失效)')
QUOTES = re.compile('“[^”]*”|「[^」]*」|『[^』]*』|"[^"\\n]*"')

def comment_status(db, settings, now):
    state = {'installed': True, 'enabled': bool(settings.get('comments')), 'target_configured': bool(re.fullmatch('[1-9][0-9]{4,19}', str(settings.get('mention_uid', '')))), 'execution': 'background_when_browsing', 'selection': 'particularly_liked', 'probability': 0.3, 'human_required': False, 'blocked': False, 'bulk_qq_digest_enabled': False}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='bilibili_comment_transport'").fetchone():
        row = db.execute('SELECT human_required,blocked_until FROM bilibili_comment_transport WHERE id=1').fetchone()
        if row:
            state.update(human_required=bool(row[0]), blocked=bool(row[0] or row[1] > now))
    return state

def status_note(cap):
    if not cap.get('enabled'):
        return '评论区@入口已接入，目前提醒开关关闭；不能说完全不支持评论。'
    if not cap.get('target_configured'):
        return '评论入口已接入，但尚未保存有效的@目标账号，不能声称已艾特。'
    if cap.get('blocked'):
        return '评论入口已接入，但现在有平台校验或等待限制，不能承诺马上发出。'
    return '评论区@的自动任务已接入并开启，特别喜欢时按配置的概率选择；不需要本轮手动评论工具。实际提交前不能说已经艾特，也不能保证通知送达。'

def correct_comment_denial(text, state):
    cap = state.get('comment_automation') or {}
    if not cap.get('installed'):
        return text
    if not cap.get('enabled'):
        replacement = '这会儿评论提醒关着'
    elif not cap.get('target_configured'):
        replacement = '评论入口有的，不过还没存好要艾特的账号'
    elif cap.get('human_required'):
        replacement = '评论现在卡在平台校验，暂时发不了'
    elif cap.get('blocked'):
        replacement = '评论现在要等平台限制解除'
    else:
        replacement = '看到特别喜欢的，有时会在评论区艾特你'
    parts = re.split('(\\n+|[。！？!?]+)', text)
    for i, part in enumerate(parts):
        clause = QUOTES.sub('', part)
        if EXEMPT.search(clause) or re.search('(?:^|[，,])\\s*(?:他说|她说|别人说|你说|你认为|他认为|她认为)', clause):
            continue
        if DENIAL.search(clause):
            parts[i] = replacement
    return ''.join(parts)
