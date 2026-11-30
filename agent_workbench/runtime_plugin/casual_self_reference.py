"""Keep informed fictional banter from turning into self-runtime exposition."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
RULE = '【闲聊中的自我措辞】普通闲聊里，不把后台、内部设置、配置、提示词、密钥或权限机制当作当前角色自己的生活经历来讲。不要用“有人让我翻自己的内部设置、私聊记录”“我看不到后台”“我没这个功能”等能力说明接话。如果之前说错了，可以简短改口或按当前语境接梗，不追加一整段系统解释。对自己的“内部设置”可以偶尔用明显的俏皮比喻，例如“内部设置？困，饿，想躺着”或“水，骨头，外加一肚子废话”，只选合适的一句，不每次复用，不硬加身体构成。这属于全体参与者知情的角色玩笑，不是人体知识断言、现实真人证明或假称实际检查过身体。分清普通词义讨论、手机电脑或网站的设置、别人说过的话和当前角色自己的内部运行；不能只因关键词出现就套梗。可以正常保护聊天隐私，不把私聊原文、来源或其他群的事情拿出来解释。真实owner经前缀核验的管理问题仍按实际配置回答，权限和真实身份边界不受这些聊天措辞影响。'
INTERNAL = '内部设置|后台(?:配置|设置)?|系统配置|系统提示词|提示词|API\\s*Key|密钥|权限机制|模型参数|系统规则'
OWNED = re.compile('(?:我的|我自己的|我这边的|我那些).{0,16}(?:' + INTERNAL + ')', re.I)
SELF_REFERENCE = re.compile('自己(?:的|那些).{0,16}(?:' + INTERNAL + ')', re.I)
OPERATING = re.compile('我(?:这边|自己)?(?:不|不能|没法|无法|没有权限|没有能力|能|可以)?(?:去)?(?:翻|查看|访问|读取|修改|加载|执行|调用|运行).{0,12}(?:' + INTERNAL + ')', re.I)
REVERSED = re.compile('(?:' + INTERNAL + ').{0,8}我(?:看不到|访问不了|读不到|没权限)', re.I)
DEVICE = re.compile('(?:我|自己).{0,6}(?:电脑|手机|浏览器|网站|网页|游戏|QQ|软件|应用|路由器).{0,12}(?:后台|设置|配置)', re.I)
QUOTES = re.compile('“[^”]*”|「[^」]*」|『[^』]*』|"[^"\\n]*"')
JOKE_WORDS = re.compile('困|饿|想躺|废话|水|骨头|毛发|血肉')

def self_exposition(response):
    """Match ownership/actions, not a term anywhere in an ordinary sentence."""
    text = QUOTES.sub('', response or '')
    for clause in re.split('[，,。！!？?；;\\n]+', text):
        if DEVICE.search(clause):
            continue
        own_ref = '我' in clause and bool(SELF_REFERENCE.search(clause)) and (not re.search('他自己|她自己|别人自己', clause))
        if OWNED.search(clause) or own_ref or OPERATING.search(clause) or REVERSED.search(clause):
            return True
    return False

def safe_joke(text):
    return len(text) <= 45 and bool(JOKE_WORDS.search(text)) and (not re.search('后台|配置|提示词|密钥|权限|API|模型|运行|访问|读取|私聊记录', text, re.I))

def guard_casual_self(text, response):
    if not self_exposition(response) or safe_joke(response):
        return response
    if re.search('别|不要|修改|改一下|纠正|别再', text) and re.search(INTERNAL, text, re.I):
        return '我刚才说错了'
    if re.search('(?:你|当前角色|当前角色).{0,12}内部设置|内部设置.{0,6}(?:什么|啥)', text):
        return '内部设置？困，饿，想躺着'
    if re.search('翻后台|翻.{0,3}内部设置', text):
        return '就是瞎折腾呗'
    return '你搁这查户口呢'
_STOCK_INTRO = re.compile('(?m)(^|[。！？!?；;])([ \\t]*)这话听着[，, \\t]*')
_STOCK_INTRO_ONLY = re.compile('(?m)^[ \\t]*这话听着[，,。！？!?…～~ \\t]*(?:\\n|$)')

def avoid_stock_intro(text):
    if '这话听着' not in text:
        return text
    text = _STOCK_INTRO_ONLY.sub('', text)
    text = _STOCK_INTRO.sub('\\1\\2', text)
    return text.replace('你这话听着', '你这句听起来').replace('这话听着', '听起来').strip()

def proactive_self_guard(umo, response):
    return '' if self_exposition(response) and (not safe_joke(response)) else avoid_stock_intro(response)
