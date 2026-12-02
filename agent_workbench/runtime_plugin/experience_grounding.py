"""Ground personal gaming claims without treating dialogue as lived experience."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import re
RULE = '【自身经历与改口】保持当前角色现有语气，但口语、接梗和角色感不能靠编亲身经历。只把本轮明确核实为你自己的经历说成玩过、打过、亲测、通关或惯常操作；喜欢不等于玩过，视频片段、别人的描述、日程、旧助手自述和聊天回执都不是亲历证据。没有游玩证据时可以说看起来、听描述感觉、要是我可能会、我猜；来源也必须确实提供，不能编造看过视频来解释。被追问实际玩没玩或指出矛盾，按现有证据回答；之前口气说满了就直接承认说错，不再补“以前玩别的游戏”“从前有类似经历”等没有来源的理由，也别反问打岔或拿“忘了”搪塞。角色设定的背景保持不变；明确的假设、引用和对玩法的讨论正常保留。'
GAMING = re.compile('游戏|通关|手感|关卡|玩过|在玩|翻抽屉|不翻|局内|上手|打过')
OWN = re.compile('我(?:自己|也|还|都|就|可是|倒是|确实|真|真的|早就|已经|之前|以前|曾经|上次|当时|刚才|刚刚|一直|经常|平时|有时候|有时|会|故意|照着|是照着|那会儿|\\s){0,6}(?:以前玩|之前玩|玩过|亲测过?|通关过?|上手玩|玩了|打过|玩的时候|故意留.{0,12}(?:不翻|不打|不做)|经常.{0,8}(?:留|翻|打))')
INVENTED_REASON = re.compile('(?:我(?:是)?(?:照着|按|靠|拿)?(?:以前|之前).{0,6}玩.{0,8}(?:游戏|那款)|以前玩别的游戏|以前玩其他游戏)')
HABIT = re.compile('我(?:有时候|有时|平时|经常|一般|习惯|都|会|就|故意|总是){0,3}.{0,10}(?:留最后|最后一个不翻|最后一关不打)')
NEGATIVE = re.compile('我(?:以前|之前|也|还|自己|确实|真的|一直|就|都)?(?:没|没有|不曾|并没|并没有|还没|未曾).{0,5}(?:玩|打|通关|亲测)')
HYPOTHETICAL = re.compile('^(?:要是|假如|如果|换作|换成|比如|例如|设想)|(?:要是我|如果我|假如我|换我|换作我|我猜|我想象|我可能会)')
ATTRIBUTED = re.compile('^(?:你|他|她|群友|别人).{0,5}(?:说|提到|表示)|^[>＞]|^(?:原文|引用|台词)')
CHALLENGE = re.compile('你.{0,8}(?:也|真|真的|到底|实际)?(?:在玩|玩过|玩了|打过|上手|亲测)|撒谎|瞎编|编的|说错|矛盾|圆谎')

def clauses(text):
    text = re.sub('“[^”]*”|「[^」]*」|『[^』]*』|"[^"\\n]*"', '', str(text))
    return [s.strip() for s in re.split('[，,。！？?!；;\\n]+', text) if s.strip()]

def unsupported(text, names=(), gaming=False):
    for clause in clauses(text):
        if HYPOTHETICAL.search(clause) or ATTRIBUTED.search(clause):
            continue
        value = NEGATIVE.sub('', clause)
        hit = OWN.search(value) or INVENTED_REASON.search(value) or (gaming and HABIT.search(value))
        mentioned = re.findall('《([^》]{2,30})》', value)
        if hit and (any((name not in names for name in mentioned)) or not any((name in value for name in names))):
            return True
    return False

def confirmed_names(memories, owner):
    names = set()
    for m in memories:
        if not owner or str(m.get('source_sender', '')) != str(owner) or m.get('subject_type') != 'bot' or (not str(m.get('source_session', '')).endswith(':FriendMessage:' + str(owner))):
            continue
        content = str(m.get('content', ''))
        if not re.search('玩过|玩了|通关|上手玩|亲测', content):
            continue
        names.update(re.findall('《([^》]{2,30})》', content))
        for name in re.findall('(?:玩过|通关过?|亲测过?|上手玩)(?:了)?[：:\\s]*([^《》，,。；;\\n]{2,30})', content):
            if name not in {'这个游戏', '那个游戏', '别的游戏', '其他游戏', '游戏'}:
                names.add(name.strip())
    return sorted(names)

def prepare(event, request, memories, owner, history, topic):
    clear_hints(request, 'experience_grounding.prepare')
    names = confirmed_names(memories, owner)
    gaming = bool(GAMING.search(topic))
    prior = [str(r['text']) for r in history if r['role'] == 'assistant']
    event._agent_experience_state = {'names': names, 'gaming': gaming, 'earlier_unverified_claim': any((unsupported(t, names, gaming) for t in prior))}
    set_hint(request, 'experience_grounding.prepare:policy0', RULE)

def guard(event, text):
    if getattr(event, '_agent_source_quote_rendered', False):
        return text
    state = getattr(event, '_agent_experience_state', None)
    if not state:
        if not hasattr(event, 'message_str'):
            return text
        state = {'names': [], 'gaming': bool(GAMING.search(str(event.message_str))), 'earlier_unverified_claim': False}
    if not unsupported(text, state['names'], state['gaming']):
        return text
    query = str(getattr(event, 'message_str', ''))
    if state['earlier_unverified_claim'] and CHALLENGE.search(query):
        return '刚才说得像亲自玩过一样 是我说错了'
    return '这只是我的猜测 不能说成自己实际玩过'
