"""A fresh owner invitation lets the character choose real, budgeted browsing."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json, re, time
from astrbot.api import logger
from contextlib import closing
from datetime import datetime
from zoneinfo import ZoneInfo
from .owner_transparency import verified_owner_private
from .bilibili_capabilities import COMMENT_RULE, comment_status, status_note
MARKER = '[agent_bilibili_invitation]'
BILI = re.compile('b\\s*站|哔哩|bilibili|刷视频', re.I)
POLICY = '主人本轮是在邀请你自己决定要不要现在刷B站，不是强制，也不要求改日程。按自己的兴趣和状态决定，可以不刷；先调用choose_bilibili_browsing，decision选start或skip。选择start时自己选1到20分钟，常用5分钟；程序会在共用预算内实际取首页推荐、追看相关推荐、抽帧和读可用字幕。不要为这个即时邀请调用choose_own_day_activity或网页搜索来代替刷视频。这是本轮确实可用的入口，不从旧聊天推断开关没接。自动浏览暂停不阻止一次新的主人明确邀请，也不会因此永久开启自动浏览。工具回执只说明决定已记录/任务已排队，不等于已经刷到内容；尚未分析的候选不能说看过。预算不足、登录失效或全局停用时如实说明，不编执行结果。最后沿用自己的口吻自然回应，不要复述接口、预算账本或工作汇报。'
POLICY += COMMENT_RULE

def invitation(text, context=''):
    text = str(text or '').strip()
    if not text or len(text) > 180:
        return False
    if re.search('别(?:去|再)?刷|(?<!要)不要(?:去|再)?刷|不许|先不|不刷|如果|假如|比如|[“「\\"]|(?:他|她|别人|群友)(?:说|让|叫)|日程|课表|重新安排', text):
        return False
    if re.search('刷过|刷了吗|刷了没|刷什么|刷啥|在刷吗|为什么|怎么实现|能不能.{0,8}功能|(?:刷|看).{0,10}(?:了吗|了没|过吗|过没|了没有)|(?:在刷|在看).{0,8}吗', text):
        return False
    if re.search('刷牙|刷脸|刷卡|刷题|刷副本|刷本|刷分|刷装备', text):
        return False
    head = re.split('[，,。；;\\n]', text, maxsplit=1)[0].strip()
    bare = re.fullmatch('(?:那|好|行|要不)*你(?:现在|这会儿)?(?:可以|要不要|想不想|有空就|自己)?(?:去)?刷(?:一会儿|一会|会儿|一下|下)?[吧呀啊呢？?。!！]*', head)
    if not (BILI.search(text) or BILI.search(context) or bare):
        return False
    if not re.search('刷|看.{0,4}(?:视频|b站|哔哩)', text, re.I):
        return False
    return bool(re.search('你.{0,8}(?:现在|可以|去|想|自己|随便|有空|能不能)|要不|去刷|随便刷|刷一会|刷会儿|你.{0,8}(?:刷|看).{0,8}[吧呀啊]$', text))

class BrowsingInvitation:

    def __init__(self, plugin):
        self.p = plugin

    def eligible(self, event):
        if not enabled('bilibili'):
            return False
        p = self.p
        return bool(p.config.get('enabled', True) and (not getattr(p, 'stopping', False)) and p.allowed(event) and verified_owner_private(event, p.config.get('owner_id', '')) and p.owner_dispatch.fresh(event) and (not event.get_extra('agent_recovery_context')) and (not event.get_extra('_betterchat_proactive')))

    def prepare(self, event, request):
        clear_hints(request, 'bilibili_invitation.prepare')
        if not self.eligible(event) or self.p.day_plan_edit.allowed(event):
            return False
        text = self.p.message_control.command_text(event)
        context = ' '.join((m['content'] for m in (getattr(request, 'contexts', None) or [])[-6:] if isinstance(m, dict) and m.get('role') in {'user', 'assistant'} and isinstance(m.get('content'), str)))[-3000:]
        if not invitation(text, context):
            return False
        event._agent_bili_invitation = {'source': str(event.message_obj.message_id), 'actor': str(event.get_sender_id()), 'session': str(event.unified_msg_origin), 'at': time.time()}
        if hasattr(event, '_agent_self_plan'):
            delattr(event, '_agent_self_plan')
        set_hint(request, 'bilibili_invitation.prepare:policy0', '\n' + MARKER + '\n' + POLICY + '\n[/agent_bilibili_invitation]')
        return True

    def expose(self, event, request):
        """Add this authorized choice for this turn; keep stored persona tools intact."""
        if not self.allowed(event):
            return False
        try:
            tool = self.p.context.get_llm_tool_manager().get_func('choose_bilibili_browsing')
        except (AttributeError, KeyError):
            tool = None
        if not tool or not tool.active:
            logger.warning('[AgentBilibiliInvitation] choice_tool_unavailable')
            return False
        if request.func_tool is None:
            from astrbot.core.agent.tool import ToolSet
            request.func_tool = ToolSet()
        request.func_tool.add_tool(tool)
        logger.info('[AgentBilibiliInvitation] current_owner_choice_tool_exposed')
        return True

    def allowed(self, event):
        snap = getattr(event, '_agent_bili_invitation', None)
        return bool(snap and self.eligible(event) and (-5 <= time.time() - snap['at'] <= 120) and (snap['source'] == str(event.message_obj.message_id)) and (snap['actor'] == str(event.get_sender_id())) and (snap['session'] == str(event.unified_msg_origin)))

    def choose(self, event, decision, minutes=5):
        from . import bilibili_task as task
        if not self.allowed(event):
            return '本轮没有新的主人刷视频邀请，未启动'
        if decision not in {'start', 'skip'} or type(minutes) is not int or (not 1 <= minutes <= 20):
            return '决定或时长无效，未启动'
        logger.info('[AgentBilibiliInvitation] choice_received decision=%s', decision)
        if decision == 'start' and (not setting('model.supports_images', False)):
            return '当前模型未配置图像能力，未启动视频分析'
        snap = event._agent_bili_invitation
        now = time.time()
        with closing(task.connect(self.p.bilibili_data / 'bilibili.sqlite3')) as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                old = db.execute('SELECT decision,window_id FROM bilibili_invitations WHERE session=? AND source_id=?', (snap['session'], snap['source'])).fetchone()
                if old:
                    window = db.execute('SELECT state,end FROM bilibili_sessions WHERE id=?', (old['window_id'],)).fetchone()
                    active = bool(window and window['state'] in {'scheduled', 'running'} and (window['end'] > now))
                    return '这条邀请已决定刷，任务仍在等待或执行；尚未分析的内容不能声称看过' if active else '这条邀请已处理，没有重复启动'
                if decision == 'skip':
                    db.execute("INSERT INTO bilibili_invitations(session,source_id,actor,created,decision,minutes,window_id) VALUES(?,?,?,?,'skip',0,NULL)", (snap['session'], snap['source'], snap['actor'], now))
                    return '已记录这次决定不刷，没有启动视频任务；自然回应即可'
                if not (self.p.bilibili_data / 'bilibili-private' / 'owner.json').is_file():
                    return '登录尚未保存，这次没有启动视频浏览'
                if task.sessions.spent(db, now) + reservation_cost() > task.sessions.budget(db):
                    return 'B站共用预算余量不足，这次没有启动浏览，也未挪用其他额度'
                current = db.execute("SELECT id FROM bilibili_sessions WHERE origin='owner_invitation' AND start<=? AND end>? AND state IN ('scheduled','running') ORDER BY id DESC LIMIT 1", (now, now)).fetchone()
                if current:
                    window = current[0]
                else:
                    day = datetime.fromtimestamp(now, calendar_zone()).date().isoformat()
                    window = db.execute("INSERT INTO bilibili_sessions(day,start,end,reason,state,origin) VALUES(?,?,?,'聊天中自己决定刷一会','scheduled','owner_invitation')", (day, now, now + minutes * 60)).lastrowid
                db.execute("INSERT INTO bilibili_invitations(session,source_id,actor,created,decision,minutes,window_id) VALUES(?,?,?,?,'start',?,?)", (snap['session'], snap['source'], snap['actor'], now, minutes, window))
                db.execute('UPDATE bilibili_settings SET wait_until=0 WHERE id=1')
                comment = comment_status(db, dict(db.execute('SELECT * FROM bilibili_settings WHERE id=1').fetchone()), now)
                return '已记录决定并接入真实浏览队列；后台会在预算内取视频、抽帧和字幕。现在只能说决定去刷，具体看了什么等实际分析记录；没有更改课表或永久开启自动浏览' + '。' + status_note(comment)
            finally:
                db.commit()
