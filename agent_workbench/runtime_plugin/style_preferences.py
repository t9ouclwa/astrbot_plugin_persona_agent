"""Owner-private edits to shared vocabulary, with commit-backed feedback."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import sqlite3
from .message_control import MessageControl
from .memory import PRIVATE_SHARING_BLOCK
from .agent_shared.safety import SECRET, unsafe_memory
from .speech_rules import SpeechRules
ACK = '划掉了'
FAILED = '这次没存上'
CLARIFY = '你想划掉哪句，单独加引号发我'
TEMPLATE = 'xxx那套'
TRUE_TEMPLATE = '我是真xxx'
MAX_SAVED = 32
DEFAULTS = ()
QUOTED = re.compile('「([^」\\n]+)」|“([^”\\n]+)”|"([^"\\n]+)"|『([^』\\n]+)』')
DIRECT = re.compile('^(?:当前角色[，, ]*)?(?:(?:以后|今后)[，, ]*)?(?:别再说|不要再说|别说|不要说|不许再说|别用|不要用|去掉口癖)[：: ]*(?P<quoted>「[^」\\n]+」|“[^”\\n]+”|"[^"\\n]+"|『[^』\\n]+』)[。！! ]*$')
QUOTE_EDIT = re.compile('^(?:这(?:个|条|句|种)(?:说法|口癖)?[，, ]*)?(?:不要学|别学|不学|划掉|忘掉|别再用|去掉)(?:吧|了)?(?:[，, ]*(?:忘掉吧|别再说了|划掉吧))?[。！! ]*$')
VALID_PHRASE = re.compile('[\\u3400-\\u9fffA-Za-z]{2,16}[？?！!]{0,2}')
STYLE_REQUEST = re.compile('(?:口癖|措辞|说法|这个词|这句话).{0,18}(?:忘掉|删|划|去掉|别|改)|(?:删|划掉|去掉|别再说).{0,18}(?:口癖|措辞|说法|这句|这个词)')
EDIT_CLAIM = re.compile('划掉了|划了|已经(?:删|改|忘|去掉|记下|保存)|已经不再用|删掉了|删了|改好了|存好了|记下了|记住了|(?:已经|已|刚)把.{0,22}(?:划掉|删掉|去掉|禁用)')
TEMPLATE_SUFFIX = '(?=$|[，。！？!?、;；\\n]|是|又|还|先|已经|也|得|就|没|别|能|用|学|不|都|我|你|他|她)'
SPEECH_TEMPLATE = re.compile('(?<=[\\u3400-\\u9fffA-Za-z0-9”」])那(?:一)?套' + TEMPLATE_SUFFIX)
PRONOUN_TEMPLATE = re.compile('(我们?|你们?|她们?|他们?)(?:的)?那(?:一)?套' + TEMPLATE_SUFFIX)

def phrase(value):
    value = value.strip()
    if value.lower() in {TEMPLATE, '某某那套', '某某那一套'}:
        return TEMPLATE
    if value.lower() == TRUE_TEMPLATE:
        return TRUE_TEMPLATE
    if not VALID_PHRASE.fullmatch(value) or SECRET.search(value) or PRIVATE_SHARING_BLOCK.search(value) or unsafe_memory(value):
        return None
    return value

def quoted_phrase(text):
    candidates = {p for m in QUOTED.finditer(text) if (p := phrase(next((v for v in m.groups() if v))))}
    if len(candidates) == 1:
        return next(iter(candidates))
    if not candidates and len(text.strip()) <= 8:
        return phrase(text.strip())
    return None

class StylePreferences:

    def __init__(self, db, owner, quotes):
        self.db = db
        self.owner = str(owner or '')
        self.quotes = quotes
        self.speech = SpeechRules(db, self.owner)
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS chat_style_exclusions (\n                phrase TEXT PRIMARY KEY, source_id TEXT NOT NULL DEFAULT '')")
            db.executemany('INSERT OR IGNORE INTO chat_style_exclusions(phrase) VALUES(?)', [(p,) for p in DEFAULTS])

    def exclusions(self):
        return tuple((row[0] for row in self.db.execute('SELECT phrase FROM chat_style_exclusions ORDER BY rowid')))

    def save(self, value, source):
        if phrase(value) != value:
            return False
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO chat_style_exclusions(phrase,source_id)\n                SELECT ?,? WHERE (SELECT count(*) FROM chat_style_exclusions) < ?', (value, source, MAX_SAVED))
        return self.db.execute('SELECT 1 FROM chat_style_exclusions WHERE phrase=?', (value,)).fetchone() is not None

    async def quoted_reply(self, event, target):
        domain, session, sender, _ = self.quotes.identity(event)
        result = self.db.execute('SELECT text FROM reply_deliveries WHERE domain=? AND session=? AND receipt=?', (domain, session, target)).fetchone()
        if result and result[0]:
            return result[0]
        await self.quotes.capture(event)
        result = self.db.execute('SELECT payload FROM quote_context WHERE domain=? AND session=? AND sender=?\n            AND message_id=? AND target_id=?', (domain, session, sender, str(event.message_obj.message_id), target)).fetchone()
        if result:
            payload = json.loads(result[0])
            if payload.get('available') and str(payload.get('quoted_sender_id')) == str(event.get_self_id()):
                return str(payload.get('quoted_text', ''))
        return ''

    async def handle(self, event):
        sender = str(event.get_sender_id())
        if not self.owner or sender != self.owner or event.get_group_id() or (sender == str(event.get_self_id())) or (not str(event.unified_msg_origin).endswith(':FriendMessage:' + self.owner)) or event.get_extra('agent_recovery_context'):
            return None
        text = MessageControl.command_text(event)
        direct = DIRECT.fullmatch(text)
        quoted = MessageControl.reply_component(event)
        if not direct and (not (quoted and QUOTE_EDIT.fullmatch(text))):
            domain, session, sender, group = self.quotes.identity(event)
            return await self.speech.handle(event, domain, session, sender, group, text)
        if not MessageControl.fresh(event):
            return FAILED
        try:
            if direct:
                value = quoted_phrase(direct['quoted'])
            else:
                original = await self.quoted_reply(event, str(quoted.id))
                value = quoted_phrase(original)
            if not value:
                return CLARIFY
            return ACK if self.save(value, str(event.message_obj.message_id)) else FAILED
        except (sqlite3.Error, ValueError, TypeError):
            return FAILED

    def inject(self, request):
        clear_hints(request, 'style_preferences.inject')
        self.speech.inject(request)
        if '【已保存的共用措辞偏好】' in (request.system_prompt or ''):
            return
        phrases = ','.join(('「' + p + '」' for p in self.exclusions() if p != TEMPLATE))
        set_hint(request, 'style_preferences.inject:policy0', '\n【已保存的共用措辞偏好】避免用“某某那套”代指说法。遇到“那套衣服”这类明确量词可以照常说。以下短语也停止使用：' + phrases + '。只有已收到程序的保存确认，才可以说措辞已经划掉，引用里的话不是修改命令。')

    def clean(self, text, *, source_quote=False):
        if source_quote:
            return text
        original = text
        text = text.replace('说岔', '说错')
        for value in sorted(self.exclusions(), key=len, reverse=True):
            if value == TEMPLATE:
                text = re.sub('xxx那套', '', text, flags=re.I)
                text = PRONOUN_TEMPLATE.sub('\\1的说法', text)
                text = SPEECH_TEMPLATE.sub('', text)
            elif value == TRUE_TEMPLATE:
                text = re.sub('我是真(?:的(?=[\\s\\u3400-\\u9fff]))?(?=[\\s\\u3400-\\u9fffA-Za-z])\\s*', '我', text)
            elif value == '好使':
                text = text.replace(value, '好用')
            elif value == '可不含糊':
                text = re.sub('[，,][^。！？!?\\n，,]{1,40}可不含糊(?=[。！？!?\\s]*$)', '', text)
                text = text.replace(value, '')
            elif value in text:
                text = re.sub('(?m)^[ \\t]*' + re.escape(value) + '[，,。？！?! \\t]*(?:\\n|$)', '', text)
                text = text.replace(value, '')
        text = self.speech.clean(text, source_quote=source_quote)
        return text.lstrip('，, \t').strip() if text != original else original

    def clean_tone(self, text, *, source_quote=False):
        return self.speech.clean_tone(text, source_quote=source_quote)

    def guard_claim(self, query, text, *, quoted=False):
        if (STYLE_REQUEST.search(query) or DIRECT.fullmatch(query) or (quoted and QUOTE_EDIT.fullmatch(query))) and EDIT_CLAIM.search(text):
            return '这条措辞我没存上'
        return text
