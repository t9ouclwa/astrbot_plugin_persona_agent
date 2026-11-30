"""AstrBot's native form and the canonical console share one configuration."""
from copy import deepcopy
import json
from .config import defaults, validate, FEATURES

JSON_PATHS = {'rules', 'schedule', 'emotion', 'memory', 'scheduled_command',
              'role.attributes', 'role.topic_aliases', 'console.group_aliases', 'model.extra_body'}
LABELS = {
    'role':'自定义人格', 'role.name':'角色名称', 'role.pronouns':'称呼与人称',
    'role.background':'背景设定', 'role.personality':'性格与交往边界', 'role.speaking_style':'说话风格',
    'role.aliases':'角色别名', 'rules':'行为规则（JSON；也可在插件控制台逐条编辑）',
    'features':'功能开关', 'model':'模型连接与计费价格', 'model.name':'模型名称（选择提供方后自动读取）',
    'model.base_url':'接口地址（选择提供方后自动读取）', 'model.pricing_confirmed':'已核对下方模型价格',
    'model.input_per_million':'每百万输入 token 价格／元', 'model.cached_input_per_million':'每百万缓存输入 token 价格／元',
    'model.output_per_million':'每百万输出 token 价格／元', 'model.supports_images':'所选模型支持图片',
    'budget':'费用与 token 控制', 'budget.cost_limit_enabled':'启用每日费用限制', 'budget.daily_limit':'每日费用上限／元',
    'budget.token_limit_enabled':'启用每日 token 限制', 'budget.daily_token_limit':'每日输入加输出 token 上限',
    'budget.timezone':'每日重置时区', 'budget.max_context_tokens':'单次输入上限／tokens',
    'budget.max_tool_calls':'每轮工具调用上限', 'budget.currency':'记账币种',
    'runtime':'运行模式', 'runtime.enabled':'启用本插件接管已配置的会话', 'runtime.mode':'模式：mock 模拟／live 正式',
    'connections':'模型与 QQ 接入范围', 'connections.provider_id':'AstrBot 模型提供方 ID',
    'connections.owner_id':'管理者 QQ', 'connections.bot_id':'机器人 QQ',
    'connections.group_ids':'接管的群号', 'connections.private_user_ids':'接管的私聊 QQ（自动包含管理者）',
    'bilibili':'B站策略（总开关在功能开关中）', 'bilibili.automatic_enabled':'允许自主安排刷视频',
    'bilibili.mention_uid':'互动管理者的 B站 UID', 'bilibili.mention_replies':'读取并回复管理者评论通知',
    'bilibili.like_probability':'喜欢后点赞概率（0—1）', 'bilibili.comment_probability':'特别喜欢后评论概率（0—1）',
    'bilibili.frame_count':'普通视频抽帧数（9 的倍数）', 'bilibili.shared_frame_count':'分享视频抽帧数（9 的倍数）',
    'console':'控制台显示', 'console.title':'控制台标题', 'schedule':'日程高级配置（JSON）',
    'emotion':'情绪基线与恢复参数（JSON）', 'memory':'记忆整理参数（JSON）',
}
for key, label in FEATURES.items():LABELS['features.'+key]=label


def encode(value, path=''):
    if path in JSON_PATHS:
        return json.dumps(value,ensure_ascii=False,indent=2)
    if isinstance(value,dict):
        return {k:encode(v, (path+'.' if path else '')+k) for k,v in value.items() if k!='schema_version'}
    return deepcopy(value)


def decode(raw,check=True):
    def read(default, incoming, path=''):
        if path in JSON_PATHS:
            if isinstance(incoming,str):
                try:return json.loads(incoming)
                except ValueError:raise ValueError(LABELS.get(path,path)+'格式不正确') from None
            return deepcopy(incoming)
        if isinstance(default,dict):
            if not isinstance(incoming,dict):raise ValueError('配置分组格式不正确：'+path)
            return {k:(v if k=='schema_version' else read(v,incoming.get(k,encode(v,(path+'.' if path else '')+k)),(path+'.' if path else '')+k)) for k,v in default.items()}
        return deepcopy(incoming)
    value=read(defaults(),dict(raw))
    return validate(value) if check else value


def schema():
    def field(value,path):
        label=LABELS.get(path,path)
        if path in JSON_PATHS:return {'type':'text','description':label,'default':encode(value,path),'editor_mode':True,'editor_language':'json'}
        if isinstance(value,dict):return {'type':'object','description':label,'items':{k:field(v,path+'.'+k) for k,v in value.items()}}
        kind='bool' if type(value) is bool else 'int' if type(value) is int else 'float' if type(value) is float else 'list' if isinstance(value,list) else 'text' if path.startswith('role.') and path.split('.')[-1] in {'background','personality','speaking_style'} else 'string'
        if path in {'budget.daily_limit','model.input_per_million','model.cached_input_per_million','model.output_per_million','bilibili.like_probability','bilibili.comment_probability'}:kind='float'
        result={'type':kind,'description':label,'default':value}
        if kind=='list':result['items_type']='string'
        if path=='runtime.mode':result['options']=['mock','live']
        if path=='budget.daily_token_limit':result['hint']='输入包含缓存输入，输出包含模型报告的输出用量；未知结果保留请求前预留。0 表示不允许本插件发起模型调用。关闭开关后仍记录用量。'
        if path=='features.bilibili':result['hint']='开启后在插件控制台扫码。需要 Node.js 24 与可用的 FFmpeg；评论和点赞另有开关。'
        if path=='connections.provider_id':result['hint']='使用 AstrBot 已配置的 OpenAI Chat Completions 兼容提供方；不在本插件保存 API 密钥。'
        return result
    return {k:field(v,k) for k,v in defaults().items() if k!='schema_version'}
