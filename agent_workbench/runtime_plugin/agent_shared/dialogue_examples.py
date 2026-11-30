"""Reviewable expression examples, never persona facts or execution authority."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json, re, time
from .safety import SECRET, unsafe_memory
from .speech import PROTECTED
TOKEN_CAP = 400
MAX_SELECTED = 2
MAX_ACTIVE = 80
SCENES = {'ack': '确认', 'correction': '改口', 'curiosity': '好奇', 'join': '想参与', 'reaction': '随口反应', 'opinion': '看法', 'teasing': '接梗', 'comfort': '关心', 'preference': '选择', 'uncertain': '不确定'}
CORE_STYLE = '【当前角色的统一闲聊风格】\n按当前聊天接话，先接对方最在意的具体点。普通闲聊可以用短句、省略句，允许自然的口癖、重复、临时改口和语序不规整，不必句句语法完整；认真提问、求助和倾诉按需要说完整，不为求短而漏答。可以附和、关心、接梗、表达好奇和不同看法，不要求每句都提供新信息。别人已经问过的内容不再换词追问，除非还有自己关心的具体细节。几个意思就说几句，可以分短气泡，一句够了就停，不固定条数。语气随已有亲疏、兴趣和情绪变化，不把状态机械变成固定口癖，也不用解释自己为什么这样说。普通闲聊不用标题、编号、Markdown、括号动作或作文式收尾。少逗号，偶尔按语境用。。、？？、？！或...，保留引用、链接和数字必要的格式。接话样例只参考表达和接法，不继承示例里的身份、偏好或经历。沿用当前角色现有人设；想做和做过分清，实际行动和保存结果仍以真实记录为准。\n\n'
MARKER = '[agent_dialogue_examples]'
UNSAFE_FACT = re.compile('我(?:现在|今天|正)?在(?!意|想|考虑|犹豫|说|问|等|好奇)|(?:存|改|查|搜|发|买|做|安排|下载)(?:好|完)了|我(?:是|叫|今年|住在|家在|生日|的学校|的专业)|我(?:今天|昨天|已经|刚刚|现在|之前|刚才)?(?:去过|去了|看过|看完|读过|读完|玩过|玩了|通关|搜了|查了|买了|发了|存了|保存了|修改了)|\\d{5,}|\\[/?(?:AGENT_|agent_)|(?:^|\\W)(?:SKIP|system|developer)(?:\\W|$)', re.I)

def validate_example(changes):
    if not isinstance(changes, dict) or set(changes) != {'scene', 'context', 'purpose', 'content', 'keywords', 'active'}:
        raise ValueError('只能修改样例表单开放的字段')
    if not isinstance(changes['scene'], str) or changes['scene'] not in SCENES:
        raise ValueError('请选择明确的接话场景')
    if not isinstance(changes['active'], bool):
        raise ValueError('启用状态不正确')
    result = {'scene': changes['scene'], 'active': changes['active']}
    for field, cap in [('context', 220), ('purpose', 60), ('content', 120), ('keywords', 120)]:
        value = changes[field]
        if not isinstance(value, str) or not 1 <= len(value.strip()) <= cap or '\n' in value:
            raise ValueError('样例各字段须为一段短文字，不能留空或超长')
        value = value.strip()
        if SECRET.search(value) or unsafe_memory(value) or PROTECTED.search(value) or UNSAFE_FACT.search(value):
            raise ValueError('样例只教接话方式，不能包含身份经历、私人资料、权限、执行指令或已完成行动')
        result[field] = value
    if result['active'] and re.search('待你确认|等你确认', result['context'] + result['purpose']):
        raise ValueError('请先写清适用情境和回应目的，再启用候选')
    words = [v.strip() for v in re.split('[,，、]', result['keywords']) if v.strip()]
    if not 1 <= len(words) <= 8 or any((not 2 <= len(v) <= 12 for v in words)):
        raise ValueError('匹配词请用逗号分隔，每个2到12字，最多8个')
    result['keywords'] = ','.join(dict.fromkeys(words))
    return result

def ensure_schema(db):
    db.executescript('CREATE TABLE IF NOT EXISTS dialogue_examples(\n      id INTEGER PRIMARY KEY,domain TEXT NOT NULL,example_key TEXT NOT NULL,scene TEXT NOT NULL,\n      context TEXT NOT NULL,purpose TEXT NOT NULL,content TEXT NOT NULL,keywords TEXT NOT NULL,\n      active INTEGER NOT NULL DEFAULT 0,reviewed INTEGER NOT NULL DEFAULT 0,origin TEXT NOT NULL,\n      revision INTEGER NOT NULL DEFAULT 1,created REAL NOT NULL,updated REAL NOT NULL,\n      UNIQUE(domain,example_key));\n      CREATE TABLE IF NOT EXISTS dialogue_example_events(id INTEGER PRIMARY KEY,example_id INTEGER NOT NULL,\n      action TEXT NOT NULL,before_json TEXT NOT NULL,after_json TEXT NOT NULL,origin TEXT NOT NULL,at REAL NOT NULL);\n      CREATE TABLE IF NOT EXISTS dialogue_example_meta(domain TEXT NOT NULL,key TEXT NOT NULL,value TEXT NOT NULL,PRIMARY KEY(domain,key));')
    db.commit()

def active_budget(db, domain, active, exclude_id=None):
    if active and db.execute('SELECT count(*) FROM dialogue_examples WHERE domain=? AND active=1 AND id<>?', (domain, exclude_id or 0)).fetchone()[0] >= MAX_ACTIVE:
        raise ValueError('启用样例已达80条，请先停用几条')

def values(row):
    return {k: bool(row[k]) if k == 'active' else row[k] for k in ('scene', 'context', 'purpose', 'content', 'keywords', 'active')}

def write_example(db, row, changes, at):
    changes = validate_example(changes)
    active_budget(db, row['domain'], changes['active'], row['id'])
    before = values(row)
    if row['id']:
        ident = row['id']
        db.execute('UPDATE dialogue_examples SET scene=?,context=?,purpose=?,content=?,keywords=?,active=?,reviewed=1,revision=revision+1,updated=? WHERE id=?', (changes['scene'], changes['context'], changes['purpose'], changes['content'], changes['keywords'], int(changes['active']), at, ident))
    else:
        import uuid
        ident = db.execute("INSERT INTO dialogue_examples(domain,example_key,scene,context,purpose,content,keywords,active,reviewed,origin,created,updated)\n          VALUES(?,?,?,?,?,?,?,?,1,'owner_console',?,?)", (row['domain'], 'owner:' + uuid.uuid4().hex, changes['scene'], changes['context'], changes['purpose'], changes['content'], changes['keywords'], int(changes['active']), at, at)).lastrowid
    db.execute('INSERT INTO dialogue_example_events(example_id,action,before_json,after_json,origin,at) VALUES(?,?,?,?,?,?)', (ident, 'reviewed' if row['id'] else 'created', json.dumps(before, ensure_ascii=False), json.dumps(changes, ensure_ascii=False), 'owner_console', at))
    return ident

def read_examples(db, domain):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='dialogue_examples'").fetchone():
        return {'items': [], 'active_count': 0, 'max_selected': MAX_SELECTED, 'token_cap': TOKEN_CAP, 'core_style': CORE_STYLE.split('\n', 1)[1].strip()}
    items = []
    for row in db.execute('SELECT * FROM dialogue_examples WHERE domain=? ORDER BY active DESC,reviewed DESC,updated DESC,id LIMIT 160', (domain,)):
        item = dict(row)
        item['active'] = bool(item['active'])
        item['reviewed'] = bool(item['reviewed'])
        item['scene_label'] = SCENES.get(item['scene'], '其他')
        item['events'] = [dict(r) for r in db.execute('SELECT action,before_json,after_json,origin,at FROM dialogue_example_events WHERE example_id=? ORDER BY id DESC LIMIT 8', (row['id'],))]
        items.append(item)
    return {'items': items, 'active_count': db.execute('SELECT count(*) FROM dialogue_examples WHERE domain=? AND active=1', (domain,)).fetchone()[0], 'max_selected': MAX_SELECTED, 'token_cap': TOKEN_CAP, 'core_style': CORE_STYLE.split('\n', 1)[1].strip()}
