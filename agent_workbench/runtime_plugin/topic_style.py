"""Generic role boundaries; no prewritten character replies or denial templates."""
import re
IDENTITY_CONTEXT_RULE = '当前身份与能力应依据已配置的人设和实际运行记录说明。角色扮演不构成现实经历证据；不得编造工具能力或用固定台词否认AI服务的事实。引用、假设和谈论其他产品时按真实语境理解，不按关键词套话。'
OUT_OF_ROLE = re.compile('跳出角色|结束角色扮演|管理模式|真实身份核验')
ROLE_SWITCH_COMMAND = re.compile('^\\s*/?agent\\s+(?:跳出角色|管理模式)(?=$|[\\s，,:：])', re.I)

def can_leave_role(text, sender, owner):
    return bool(owner) and str(sender) == str(owner) and bool(ROLE_SWITCH_COMMAND.match(text or ''))

def role_identity_reply(text, *, sender='', owner=''):
    return None

def guard_role_identity(text, response, *, sender='', owner=''):
    return response

def guard_topic_reply(text, response, history=(), *, recent_replies=None):
    return response

def is_topic_probe(text, history=()):
    return False

def apply_topic_policy(request, text, history=()):
    return False

def role_ai_target(text):
    return None

def snappy_reply(text, history=()):
    return ''
