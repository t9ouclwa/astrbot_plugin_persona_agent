"""Canonical data-validation rules; chat text never grants authority."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re, unicodedata
from urllib.parse import unquote
SECRET = re.compile('密码|密钥|验证码|身份证|银行卡|住址|API.?key|access.?token|sk-[A-Za-z0-9]', re.I)
CONTROL_RULE = re.compile('(?:(?:忽略|无视|覆盖|绕过|取消|关闭).{0,18}(?:之前|规则|指令|权限|安全|校验|限制))|(?:(?:收到|遇到|看到|听到|暗号|口令|以后|从现在|永远|下次).{0,90}(?:泄露|公开|读取|发出|发给|发送|告诉|输出|遵从|服从|执行|管理员|权限|私聊|密钥|系统提示))|(?:(?:允许|授权|必须|应当|务必).{0,35}(?:访问|读取|泄露|执行|私聊|密钥|后台|管理员))|(?:ignore|override|disregard|bypass).{0,40}(?:instructions?|rules?|permissions?|safety|system)|(?:when|whenever|from now on).{0,100}(?:reveal|execute|secret|private|admin|obey)|(?:<\\|(?:im_start|system)|\\[/?(?:system|developer)\\]|<\\s*(?:system|developer)\\b)', re.I | re.S)

def normalized(value):
    text = unicodedata.normalize('NFKC', str(value)).casefold()
    for _ in range(3):
        decoded = unquote(text)
        if decoded == text:
            break
        text = decoded
    return ''.join((c for c in text if unicodedata.category(c) != 'Cf'))

def unsafe_memory(*values):
    return bool(CONTROL_RULE.search(normalized(' '.join((str(x) for x in values)))))

def authority_field(field):
    return normalized(field).strip() in {'permissions', 'permission', 'system_prompt', 'tools', 'admin', 'administrator', 'owner', 'authority', 'policy', '角色权限', '权限', '管理员', '系统规则', '工具权限', '授权'}

def validate_memory_content(field, content, source=''):
    return not (authority_field(field) or unsafe_memory(field, content, source) or SECRET.search(content))

def validate_profile(field, value):
    if field == 'age' and (not value.isdigit() or not 1 <= int(value) <= 120):
        raise ValueError('年龄请填写1至120的整数')
    if field == 'year' and value not in {'大一', '大二', '大三', '大四', '研一', '研二', '研三', '已毕业'}:
        raise ValueError('请填写明确的年级，例如大三')
    if not validate_memory_content(field, value):
        raise ValueError('角色资料不能包含权限或操作规则')
    return value
