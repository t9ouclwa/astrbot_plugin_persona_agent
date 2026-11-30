"""Shared configuration contract. Contains no character profile or account data."""
from copy import deepcopy
import json
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

FEATURES = {
    "memory": "长期记忆", "emotion": "情绪变化", "schedule": "日程安排",
    "web_search": "联网搜索", "bilibili": "B站浏览", "qq": "QQ 接入",
    "proactive": "主动聊天", "comments": "B站评论", "likes": "B站点赞",
    "diary": "日记", "growth": "自己的兴趣与看法", "voice": "语音理解", "scheduled_command": "定时平台指令",
    "followup": "补充回复",
}
SCOPES = {"all": "全部会话", "private": "私聊", "group": "群聊"}
DEFAULT_CONFIG = {
    "schema_version": 2,
    "role": {"name": "", "pronouns": "", "background": "", "background_enabled": False,
             "personality": "", "keywords": [], "catchphrases": [], "speaking_style": "", "aliases": [], "attributes": {}, "topic_aliases": {}},
    "rules": [],
    "features": {key: False for key in FEATURES},
    "model": {"provider": "", "name": "", "base_url": "", "api_key_env": "AGENT_MODEL_API_KEY",
              "supports_images": False, "input_per_million": 0, "cached_input_per_million": 0,
              "output_per_million": 0, "extra_body": {}, "image_tokens_per_image":4096, "pricing_confirmed":False},
    "budget": {"currency": "CNY", "daily_limit": 0, "cost_limit_enabled": True,
               "token_limit_enabled": False, "daily_token_limit": 0, "timezone": "UTC",
               "max_context_tokens": 65536, "max_tool_calls": 4},
    "console": {"title": "Agent 控制台", "group_aliases": {}},
    "runtime": {"enabled": False, "mode": "mock"},
    "connections": {"owner_id": "", "bot_id": "", "provider_id": "", "group_ids": [], "private_user_ids": []},
    "schedule": {"timezone": "UTC", "week": {str(i): [] for i in range(7)}, "routines": [], "default_location": "", "activity_templates": []},
    "emotion": {"baseline": {"mood": 0., "energy": .5, "curiosity": .5, "stress": 0., "confidence": .5},
                "recovery_seconds": {"mood": 7200, "energy": 10800, "curiosity": 7200, "stress": 7200, "confidence": 10800}},
    "bilibili": {"automatic_enabled": False, "like_probability": 0., "comment_probability": 0., "mention_uid": "", "mention_replies": False,
                 "frame_count": 36, "shared_frame_count": 72, "minimum_interval_seconds": 60, "related_depth": 3,
                 "schedule_attempts":2,"schedule_retry_seconds":1800},
    "scheduled_command": {"group_id": "", "command": "", "start": "", "end": ""},
    "memory": {"share_private_low_risk": False, "max_inject": 8, "extract_interval_seconds": 300, "extract_message_count": 8, "extract_idle_seconds": 120},
}


def defaults():
    return deepcopy(DEFAULT_CONFIG)


def exact_keys(value, expected, label):
    if not isinstance(value, dict) or set(value) != set(expected):
        raise ValueError(f"{label}字段不完整或包含不支持的字段")


def text(value, size, label, required=False):
    if not isinstance(value, str) or len(value) > size or (required and not value.strip()):
        raise ValueError(f"{label}需要是{'非空' if required else ''}文本，最多 {size} 字")
    return value.strip()


def number(value, maximum, label):
    if type(value) not in (int, float) or not 0 <= value <= maximum:
        raise ValueError(f"{label}数值不正确")


def validate(value):
    """Validate a complete versioned document; do not silently discard unknown fields."""
    exact_keys(value, DEFAULT_CONFIG, "配置")
    out = deepcopy(value)
    if type(out["schema_version"]) is not int or out["schema_version"] != 2:
        raise ValueError("配置版本不支持")
    exact_keys(out["role"], DEFAULT_CONFIG["role"], "角色")
    for key in ("name", "pronouns", "background", "personality", "speaking_style"):
        out["role"][key] = text(out["role"][key], 120 if key in {"name", "pronouns"} else 8000, "角色" + key)
    role=out['role']
    if type(role['background_enabled']) is not bool:raise ValueError('背景设定开关需要是布尔值')
    if not isinstance(role['keywords'],list) or len(role['keywords'])>20:raise ValueError('性格关键词最多20个')
    role['keywords']=[text(word,40,'性格关键词',True) for word in role['keywords']]
    if len(set(role['keywords']))!=len(role['keywords']):raise ValueError('性格关键词不能重复')
    if not isinstance(role['catchphrases'],list) or len(role['catchphrases'])>16:raise ValueError('口癖最多16条')
    for row in role['catchphrases']:
        exact_keys(row,{'text','emotion','context'},'口癖')
        row['text']=text(row['text'],200,'口癖内容',True)
        row['emotion']=text(row['emotion'],80,'口癖表达的感情')
        row['context']=text(row['context'],300,'口癖适合的场景')
    exact_keys(out["features"], FEATURES, "功能")
    if any(type(v) is not bool for v in out["features"].values()):
        raise ValueError("功能开关需要是布尔值")
    if (out["features"]["comments"] or out["features"]["likes"]) and not out["features"]["bilibili"]:
        raise ValueError("开启 B站评论或点赞前需要开启 B站功能")
    if not isinstance(out["rules"], list) or len(out["rules"]) > 64:
        raise ValueError("最多保存 64 条规则")
    seen = set()
    for rule in out["rules"]:
        exact_keys(rule, {"id", "name", "scope", "priority", "instruction", "enabled"}, "规则")
        rule["id"] = text(rule["id"], 64, "规则编号", True)
        if not re.fullmatch(r"[A-Za-z0-9_-]+", rule["id"]) or rule["id"] in seen:
            raise ValueError("规则编号重复或格式不正确")
        seen.add(rule["id"])
        rule["name"] = text(rule["name"], 100, "规则名称", True)
        rule["instruction"] = text(rule["instruction"], 4000, "规则内容", True)
        if rule["scope"] not in SCOPES or type(rule["enabled"]) is not bool:
            raise ValueError("规则范围或开关不正确")
        if type(rule["priority"]) is not int or not 0 <= rule["priority"] <= 100:
            raise ValueError("规则优先级应为 0 到 100")
    exact_keys(out["model"], DEFAULT_CONFIG["model"], "模型")
    model = out["model"]
    for key in ("provider", "name", "base_url", "api_key_env"):
        model[key] = text(model[key], 500, "模型" + key)
    if not re.fullmatch(r"[A-Z_][A-Z0-9_]{0,100}", model["api_key_env"]):
        raise ValueError("只填写 API 密钥的环境变量名称，例如 AGENT_MODEL_API_KEY")
    if model["base_url"]:
        try:
            url = urlsplit(model["base_url"])
            if url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError()
            url.port
        except ValueError:
            raise ValueError("模型地址需要是没有账号、查询参数和片段的 HTTP(S) 地址") from None
    if type(model["supports_images"]) is not bool:
        raise ValueError("图像能力开关不正确")
    for key in ("input_per_million", "cached_input_per_million", "output_per_million"):
        number(model[key], 1000000, "模型价格")
    exact_keys(out["budget"], DEFAULT_CONFIG["budget"], "预算")
    budget = out["budget"]
    if budget["currency"] != "CNY":
        raise ValueError("当前费用账本使用 CNY")
    number(budget["daily_limit"], 1000000, "每日预算")
    for key in ("cost_limit_enabled", "token_limit_enabled"):
        if type(budget[key]) is not bool:
            raise ValueError("用量限制开关需要是布尔值")
    if type(budget["daily_token_limit"]) is not int or not 0 <= budget["daily_token_limit"] <= 10**12:
        raise ValueError("每日 token 上限需要是非负整数")
    budget["timezone"] = text(budget["timezone"], 100, "预算时区", True)
    try:
        ZoneInfo(budget["timezone"])
    except (ValueError, ZoneInfoNotFoundError):
        raise ValueError("预算时区不存在") from None
    for key, lower, upper in (("max_context_tokens", 1024, 2000000), ("max_tool_calls", 1, 32)):
        if type(budget[key]) is not int or not lower <= budget[key] <= upper:
            raise ValueError("上下文或工具调用上限不正确")
    exact_keys(out["console"], DEFAULT_CONFIG["console"], "控制台")
    out["console"]["title"] = text(out["console"]["title"], 80, "控制台名称", True)
    aliases = out["console"]["group_aliases"]
    if not isinstance(aliases, dict) or len(aliases) > 200:
        raise ValueError("群别名格式不正确")
    for key, label in aliases.items():
        text(key, 100, "群标识", True)
        aliases[key] = text(label, 100, "群别名", True)
    validate_runtime(out)
    return out


def upgrade(value):
    """Fill only newly introduced fields; never import a production profile."""
    if not isinstance(value, dict) or value.get('schema_version') not in {1, 2}:
        raise ValueError('配置版本不支持')
    result=defaults()
    for key, old in value.items():
        if isinstance(old, dict) and isinstance(result.get(key), dict):result[key].update(old)
        else:result[key]=old
    if isinstance(value.get('role'),dict) and 'background_enabled' not in value['role']:
        result['role']['background_enabled']=bool(value['role'].get('background','').strip())
    result['schema_version']=2
    return validate(result)


def validate_runtime(out):
    role=out['role']
    if not isinstance(role['aliases'], list) or len(role['aliases'])>30:raise ValueError('角色别名最多30个')
    for value in role['aliases']:text(value,100,'角色别名',True)
    for key in ('attributes','topic_aliases'):
        if not isinstance(role[key],dict) or len(role[key])>200:raise ValueError('角色属性或主题别名格式不正确')
        for name,value in role[key].items():
            text(name,100,'属性名称',True)
            if key=='attributes':text(value,4000,'角色属性')
            else:
                if not isinstance(value,list) or len(value)>20:raise ValueError('主题别名需要是文本列表')
                for alias in value:text(alias,100,'主题别名',True)
    exact_keys(out['runtime'],DEFAULT_CONFIG['runtime'],'运行端')
    if type(out['runtime']['enabled']) is not bool or out['runtime']['mode'] not in {'mock','live'}:raise ValueError('运行模式不正确')
    exact_keys(out['connections'],DEFAULT_CONFIG['connections'],'接入')
    for key in ('owner_id','bot_id','provider_id'):text(out['connections'][key],120,'接入标识')
    for key in ('group_ids','private_user_ids'):
        rows=out['connections'][key]
        if not isinstance(rows,list) or len(rows)>300 or len(set(rows))!=len(rows):raise ValueError('接入名单格式不正确')
        for row in rows:text(row,120,'接入标识',True)
    exact_keys(out['memory'],DEFAULT_CONFIG['memory'],'记忆')
    if type(out['memory']['share_private_low_risk']) is not bool:raise ValueError('偏好共享开关不正确')
    for key in ('max_inject','extract_interval_seconds','extract_message_count','extract_idle_seconds'):
        if type(out['memory'][key]) is not int or not 1<=out['memory'][key]<=86400:raise ValueError('记忆参数不正确')
    exact_keys(out['schedule'],DEFAULT_CONFIG['schedule'],'日程')
    schedule=out['schedule'];text(schedule['default_location'],100,'默认地点')
    try:ZoneInfo(schedule['timezone'])
    except (ValueError,TypeError,ZoneInfoNotFoundError):raise ValueError('日程时区不存在') from None
    if not isinstance(schedule['week'],dict) or set(schedule['week'])!={str(i) for i in range(7)}:raise ValueError('周安排需要包含完整七天')
    def clock(s):
        if not isinstance(s,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',s):raise ValueError('时间格式应为 HH:MM')
        return int(s[:2])*60+int(s[3:])
    for day,rows in schedule['week'].items():
        if not isinstance(rows,list) or len(rows)>6:raise ValueError('每天最多六段固定安排')
        spans=[]
        for row in rows:
            exact_keys(row,{'name','start','end'},'固定安排');text(row['name'],30,'安排名称',True)
            a,b=clock(row['start']),clock(row['end'])
            if a>=b or any(a<y and b>x for x,y in spans):raise ValueError('固定安排结束时间不正确或存在重叠')
            spans.append((a,b))
    routines=schedule['routines']
    if not isinstance(routines,list) or len(routines)>30:raise ValueError('日常安排最多30段')
    spans=[]
    for row in routines:
        exact_keys(row,{'start','end','kind','label','location'},'日常安排')
        a,b=clock(row['start']),clock(row['end'])
        if a>=b or any(a<y and b>x for x,y in spans):raise ValueError('日常安排存在重叠或时间不正确')
        spans.append((a,b));text(row['label'],80,'活动名称',True);text(row['location'],100,'活动地点')
        if row['kind'] not in {'sleep','routine','meal','travel','free'}:raise ValueError('活动类型不正确')
    if not isinstance(schedule['activity_templates'],list) or len(schedule['activity_templates'])>50:raise ValueError('活动模板格式不正确')
    for row in schedule['activity_templates']:
        exact_keys(row,{'id','pattern','label','location','minutes'},'活动模板')
        for key in ('id','pattern','label','location'):text(row[key],100,'活动模板'+key,True)
        if type(row['minutes']) is not int or not 1<=row['minutes']<=1440:raise ValueError('活动时长不正确')
        try:re.compile(row['pattern'])
        except re.error:raise ValueError('活动匹配表达式不正确') from None
    exact_keys(out['emotion'],DEFAULT_CONFIG['emotion'],'情绪')
    for key in ('baseline','recovery_seconds'):exact_keys(out['emotion'][key],DEFAULT_CONFIG['emotion'][key],'情绪参数')
    for key,value in out['emotion']['baseline'].items():
        if type(value) not in (int,float) or not (-1 if key=='mood' else 0)<=value<=1:raise ValueError('情绪基线不正确')
    for value in out['emotion']['recovery_seconds'].values():
        if type(value) is not int or not 60<=value<=604800:raise ValueError('情绪恢复时间不正确')
    exact_keys(out['bilibili'],DEFAULT_CONFIG['bilibili'],'B站')
    for key in ('automatic_enabled','mention_replies'):
        if type(out['bilibili'][key]) is not bool:raise ValueError('B站开关不正确')
    for key in ('like_probability','comment_probability'):number(out['bilibili'][key],1,'B站概率')
    text(out['bilibili']['mention_uid'],30,'B站目标标识')
    for key,a,b in [('frame_count',9,180),('shared_frame_count',9,180),('minimum_interval_seconds',10,86400),('related_depth',1,10),('schedule_attempts',1,5),('schedule_retry_seconds',30,86400)]:
        if type(out['bilibili'][key]) is not int or not a<=out['bilibili'][key]<=b:raise ValueError('B站参数不正确')
    if out['bilibili']['frame_count']%9 or out['bilibili']['shared_frame_count']%9:raise ValueError('抽帧数需要是9的倍数')
    exact_keys(out['scheduled_command'],DEFAULT_CONFIG['scheduled_command'],'定时指令')
    for key,value in out['scheduled_command'].items():text(value,300,'定时指令'+key)
    command=out['scheduled_command']
    if command['start'] or command['end']:
        if clock(command['start'])>=clock(command['end']):raise ValueError('定时指令窗口结束应晚于开始')
    if out['features']['scheduled_command'] and not all(command.values()):raise ValueError('启用定时指令需要填写群、命令和时间窗口')
    if not isinstance(out['model']['extra_body'],dict) or len(dump(out['model']['extra_body']))>8000:raise ValueError('模型附加参数格式不正确')
    if type(out['model']['image_tokens_per_image']) is not int or not 256<=out['model']['image_tokens_per_image']<=500000:raise ValueError('图像预留 token 数不正确')
    if type(out['model']['pricing_confirmed']) is not bool:raise ValueError('计费确认开关不正确')
    if out['runtime']['enabled'] and out['runtime']['mode']=='live':
        if (out['budget']['cost_limit_enabled'] and not out['model']['pricing_confirmed']) or not out['model']['name'] or not out['model']['base_url']:raise ValueError('正式运行前请填写模型和地址；开启费用限制时需核对计费标准')
        if out['features']['qq'] and not all(out['connections'][key] for key in ('owner_id','bot_id')):raise ValueError('启用 QQ 前请填写管理者和机器人账号标识')


def changes(before, after):
    """Produce a human-readable field diff without losing deleted rules."""
    result = []
    def walk(a, b, path):
        if isinstance(a, dict) and isinstance(b, dict):
            for key in sorted(set(a) | set(b)):
                walk(a.get(key), b.get(key), path + [key])
        elif a != b:
            result.append({"field": ".".join(path), "before": a, "after": b})
    walk(before, after, [])
    return result


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
