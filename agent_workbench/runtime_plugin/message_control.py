"""Explicit owner-directed dispatch and self-message recall; deny inferred routing."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio
import re
import time
import logging
try:
    from .protocol_guard import has_internal_protocol
    from .error_guard import has_internal_error
    from .dispatch_status import DispatchStatus
    from .outbound_coordinator import OutboundSkipped
    from .name_call import kind
except ImportError:
    from protocol_guard import has_internal_protocol
    from error_guard import has_internal_error
    from dispatch_status import DispatchStatus
    from outbound_coordinator import OutboundSkipped
    from name_call import kind

def restrict_tools(request, allow_quote=False, allow_group_read=False, allow_page_read=False, allow_owner_dispatch=False, allow_owner_topic=False, allow_day_plan=False, allow_moegirl=False, allow_self_plan=False, allow_bilibili_invitation=False):
    tools = getattr(request, 'func_tool', None)
    if tools:
        for tool in list(tools.tools):
            allowed = {'web_search_anysearch'} | ({'search_moegirl'} if allow_moegirl else set()) | ({'select_quote_target'} if allow_quote else set()) | ({'read_group_context'} if allow_group_read else set()) | ({'read_public_page'} if allow_page_read else set()) | ({'prepare_owner_group_message'} if allow_owner_dispatch else set()) | ({'reply_owner_group_topic'} if allow_owner_topic else set()) | ({'save_own_day_activity'} if allow_day_plan else set()) | ({'choose_own_day_activity'} if allow_self_plan else set())
            if allow_bilibili_invitation:
                allowed.add('choose_bilibili_browsing')
            if tool.name not in allowed:
                tools.remove_tool(tool.name)
    policy = '当前普通回复只发回当前会话，不根据昵称、记忆或“去群里”猜目标群。回复当前会话直接输出聊天正文，用正常换行交给发送器分气泡；不要手写send_message_to_user调用、DSML、XML调用标记或参数JSON。内部调用协议不是给用户看的回复。没有执行跨会话发送就不能说已经发了。只有真实 owner 私聊明确提供目标号码和原文，通过明确的自然群号原文指令、“发群 群号 原文”、owner专用待发送正文确认或“发私聊 QQ号 原文”入口发送，目标必须在相应白名单，不按昵称猜号码。撤回通过专用入口校验自己的消息，成功与否以接口结果为准，不假装已经撤回。'
    policy += 'owner私聊要求“去群里纠正一下”时，另有专用课表纠正入口，只能依据固定课表、实际群消息与真实回执更正当前角色自己的课表误报；群号不明确且存在多个候选时需先确认目标，不把私聊原文发到群里，不声称完全没有发群消息功能。owner明确要求“你自己圆回去”解释误发报错时，还有核验唯一原群后直接发简短角色解释的入口，不需要再等群友艾特。其他跨会话发送仍按原入口。'
    request.system_prompt = (getattr(request, 'system_prompt', None) or '') + '\n' + policy
TAROT_GROUP = ''
TAROT_COMMAND = '.draw 单张塔罗牌'
TAROT_RESULT_SENDERS = frozenset({'', ''})
TAROT_RESULT_HEADER = re.compile('^(?:\\[|来看看)(?P<name>[^\\]\\r\\n]{1,80}?)(?:\\]抽到了|抽到了什么)[：:]\\s*\\n\\s*【\\d+】[^\\r\\n]*(?:正位|逆位)')
TAROT_END = '。！!～~ '
TAROT_HOW = re.compile('(?:我教过你的[，,\\s]*)?(?:你)?(?:发|用|打)什么(?:指令|命令)(?:可以|能)?抽(?:塔[罗羅])?牌|(?:你)?怎么抽(?:塔[罗羅])?牌')
TAROT_LEARN = re.compile('(?:你)?(?:学(?:一下|下|学)|记(?:住|一下|下))(?:他们|别人|群友)?(?:是)?怎么抽(?:塔[罗羅])?牌(?:吧|啊|呀)?')
TAROT_REQUEST = re.compile('(?:帮我)?(?:抽牌|抽(?:一)?张牌)')
TAROT_EXPLICIT = re.compile('(?:我说[，,\\s]*)?(?:(?:你(?:自己)?|帮我|给我)\\s*)?抽(?:一?张)?塔[罗羅]牌(?:吧|啊|呀)?')
TAROT_TYPE_FOLLOWUP = frozenset({'那你打啊', '你打啊', '你自己打啊'})
TAROT_TYPE_CONTEXT = re.compile('(?:那)?你(?:就)?自己打(?:同样|一样)的字(?:就行了)?(?:啊|呀|吧)?')
TAROT_FOLLOWUP = re.compile('(?:那)?你自己抽(?:吧|啊|呀)?|那你打啊|你打啊|你自己打啊')

class MessageControl:

    def __init__(self, context, config, db):
        self.context = context
        self.config = config
        self.db = db
        self.stopped = False
        self.api_original = None
        self.tool_original = None
        self.reply_tracker = None
        self.delivery_observer = None
        self.delivery_tracker = None
        db.execute('CREATE TABLE IF NOT EXISTS sent_receipts (\n            session TEXT,message_id TEXT,created REAL,recalled INTEGER DEFAULT 0,\n            PRIMARY KEY(session,message_id))')
        db.commit()
        db.execute('CREATE TABLE IF NOT EXISTS message_operations (\n            session TEXT,message_id TEXT,response TEXT,created REAL,\n            PRIMARY KEY(session,message_id))')
        db.commit()
        self.status = DispatchStatus(db, config)

    def groups(self):
        return {str(g) for g in self.config.get('group_ids', [])}

    @staticmethod
    def fresh(event):
        if getattr(event, 'get_extra', lambda key: None)('agent_recovery_context'):
            return False
        try:
            stamp = float(event.message_obj.timestamp)
        except (AttributeError, TypeError, ValueError):
            return False
        return -10 <= time.time() - stamp <= 120

    def remember_outcome(self, event, action, target, state, receipt=''):
        try:
            self.status.record(event, action, target, state, receipt)
        except Exception:
            logging.getLogger(__name__).warning('Dispatch outcome persistence deferred; native delivery result unchanged')

    @staticmethod
    def reply_component(event):
        return next((c for c in getattr(event.message_obj, 'message', []) or [] if c.__class__.__name__ == 'Reply' or str(getattr(c, 'type', '')).lower() == 'reply'), None)

    @classmethod
    def command_text(cls, event):
        if cls.reply_component(event):
            parts = [str(c.text) for c in event.message_obj.message if c.__class__.__name__ == 'Plain' or str(getattr(c, 'type', '')).lower() == 'plain']
            return ''.join(parts).strip()
        return (event.message_str or '').strip()

    def owner_group_quote(self, event):
        if str(event.get_sender_id()) != str(self.config.get('owner_id')) or not event.get_group_id():
            return None
        if not re.fullmatch('/?(?:你)?(?:撤回|撤掉)(?:这条|一下)?[!！。]?', self.command_text(event)):
            return None
        reply = self.reply_component(event)
        return str(reply.id) if reply else None

    @staticmethod
    def unwrap(data):
        return data['data'] if isinstance(data, dict) and isinstance(data.get('data'), dict) else data

    def platform_for(self, client):
        if client is None:
            return None
        for adapter in self.context.platform_manager.get_insts():
            try:
                if adapter.get_client() is client:
                    return str(adapter.meta().id)
            except Exception:
                continue
        return None

    def record_send(self, platform, action, params, result):
        if isinstance(result, dict) and (result.get('status') == 'failed' or result.get('retcode', 0) not in (0, None)):
            return
        result = self.unwrap(result)
        if not isinstance(result, dict) or not result.get('message_id'):
            return
        if action == 'send_group_msg':
            target = str(params.get('group_id') or '')
            if target not in self.groups():
                return
            session = platform + ':GroupMessage:' + target
        elif action == 'send_private_msg':
            target = str(params.get('user_id') or '')
            if target not in {str(x) for x in self.config.get('private_user_ids', [])}:
                return
            session = platform + ':FriendMessage:' + target
        else:
            return
        self.db.execute('INSERT OR IGNORE INTO sent_receipts(session,message_id,created) VALUES(?,?,?)', (session, str(result['message_id']), time.time()))
        self.db.commit()
        if self.reply_tracker:
            self.reply_tracker.confirm_send(platform, action, params, result)
        if self.delivery_observer:
            try:
                self.delivery_observer(platform, action, params, result)
            except Exception:
                logging.getLogger(__name__).warning('Public life receipt indexing deferred')

    def install(self):
        from aiocqhttp import CQHttp
        from astrbot.core.tools.message_tools import SendMessageToUserTool
        self.api_original = CQHttp.call_action
        self.tool_original = SendMessageToUserTool.call
        api_original = self.api_original
        tool_original = self.tool_original
        control = self

        def plan_permitted(client, action, params):
            guard = getattr(control, 'plan_delivery_guard', None)
            if control.stopped or not guard or action not in {'send_group_msg', 'send_private_msg', 'send_msg'}:
                return True
            coordinator = getattr(control, 'outbound', None)
            job = coordinator.current.get() if coordinator else None
            try:
                platform = control.platform_for(client)
                return not platform or guard(platform, action, params, job_id=job.ident if job else '', kind=job.kind if job else 'normal')
            except Exception:
                logging.getLogger(__name__).warning('Plan send verification unavailable; submission withheld')
                return False

        async def native_call(client, action, **params):
            if not plan_permitted(client, action, params):
                raise OutboundSkipped()
            if not control.stopped and action in {'send_group_msg', 'send_private_msg', 'send_msg'} and has_internal_error(params.get('message')):
                logging.getLogger(__name__).warning('Suppressed internal service error before QQ send')
                return False
            if not control.stopped and action in {'send_group_msg', 'send_private_msg', 'send_msg'} and has_internal_protocol(params.get('message')):
                logging.getLogger(__name__).warning('Blocked internal protocol text before QQ send')
                return False
            unit = None
            if not control.stopped and control.delivery_tracker and (action in {'send_group_msg', 'send_private_msg', 'send_msg'}):
                try:
                    platform = control.platform_for(client)
                    if platform:
                        unit = control.delivery_tracker.begin(platform, action, params)
                except OutboundSkipped:
                    raise
                except Exception:
                    logging.getLogger(__name__).warning('Reply send preparation could not be recorded; no delivery assumed')
            try:
                result = await api_original(client, action, **params)
            except BaseException:
                if unit:
                    try:
                        control.delivery_tracker.finish(unit, raised=True)
                    except Exception:
                        logging.getLogger(__name__).warning('Reply send uncertainty persistence deferred')
                raise
            if unit:
                try:
                    control.delivery_tracker.finish(unit, result)
                except Exception:
                    logging.getLogger(__name__).warning('Confirmed reply persistence deferred; native result unchanged')
            if not control.stopped and action in {'send_group_msg', 'send_private_msg'}:
                try:
                    platform = control.platform_for(client)
                    if platform:
                        control.record_send(platform, action, params, result)
                except Exception:
                    pass
            return result

        async def api_call(client, action, **params):
            if control.stopped:return await api_original(client,action,**params)
            if getattr(control,'native_scoped',False):
                from .request_budget import CURRENT_SCOPE
                from .usage_meter import USAGE_SOURCE
                coordinator=getattr(control,'outbound',None)
                group=params.get('group_id');user=params.get('user_id')
                target_allowed=(str(group) in control.groups() if group else str(user) in {str(v) for v in control.config.get('private_user_ids',[])})
                own=bool(CURRENT_SCOPE.get() or USAGE_SOURCE.get() or (coordinator and coordinator.current.get()) or (live() and enabled('qq') and target_allowed))
                if not own:return await api_original(client,action,**params)
            if not live() or not enabled('qq'):raise RuntimeError('qq_transport_disabled')
            coordinator = getattr(control, 'outbound', None)
            platform = control.platform_for(client) if coordinator and (not control.stopped) else None
            if platform and action in {'send_group_msg', 'send_private_msg', 'send_msg'}:
                group = params.get('group_id')
                session = platform + (':GroupMessage:' + str(group) if group else ':FriendMessage:' + str(params.get('user_id') or ''))

                async def send():
                    job = coordinator.current.get()
                    call = native_call(client, action, **params)
                    return await asyncio.wait_for(call, 8) if job and job.kind == 'management' else await call
                try:
                    return await coordinator.submit(session, send, guard=lambda: plan_permitted(client, action, params))
                except OutboundSkipped:
                    job = coordinator.current.get()
                    if job and job.kind == 'normal':
                        return False
                    raise
            return await native_call(client, action, **params)

        async def tool_call(tool, context, **kwargs):
            event = context.context.event
            if getattr(control,'native_scoped',False) and not control.in_scope(event):
                return await tool_original(tool,context,**kwargs)
            current = str(event.unified_msg_origin)
            target = str(kwargs.get('session') or current)
            if not control.stopped and control.platform_for(getattr(event, 'bot', None)) and (target != current):
                return '拒绝跨会话发送：不能猜目标。请 owner 私聊使用“发群 群号 原文”或“发私聊 QQ号 原文”，本次没有发送任何消息。'
            return await tool_original(tool, context, **kwargs)
        self.api_wrapper = api_call
        self.tool_wrapper = tool_call
        CQHttp.call_action = api_call
        SendMessageToUserTool.call = tool_call

    def stop(self):
        self.stopped = True
        if self.api_original:
            from aiocqhttp import CQHttp
            from astrbot.core.tools.message_tools import SendMessageToUserTool
            if CQHttp.call_action is self.api_wrapper:
                CQHttp.call_action = self.api_original
            if SendMessageToUserTool.call is self.tool_wrapper:
                SendMessageToUserTool.call = self.tool_original

    async def call(self, event, action, **params):
        verified_recall = params.pop('_verified_recall', None)
        coordinator = getattr(self, 'outbound', None)

        async def native():
            return await event.bot.call_action(action=action, self_id=event.get_self_id(), **params)
        if coordinator and action in {'send_group_msg', 'send_private_msg', 'delete_msg'}:
            current = str(event.unified_msg_origin)
            platform = current.split(':', 1)[0]
            session = platform + ':GroupMessage:' + str(params['group_id']) if action == 'send_group_msg' else platform + ':FriendMessage:' + str(params['user_id']) if action == 'send_private_msg' else str(verified_recall or current)

            def authorized():
                return not self.stopped and str(event.get_sender_id()) == str(self.config.get('owner_id')) and self.fresh(event)
            if action == 'delete_msg':
                result = await coordinator.submit(session, lambda: asyncio.wait_for(native(), 8), kind='management', guard=authorized, recall_exception=bool(verified_recall))
            else:
                accepted, result = await coordinator.run('management', session, native, guard=authorized)
                if not accepted:
                    raise ValueError('操作在提交前已取消')
        else:
            result = await asyncio.wait_for(native(), 8)
        if isinstance(result, dict) and (result.get('status') == 'failed' or result.get('retcode', 0) != 0):
            raise RuntimeError('platform action failed')
        return self.unwrap(result)

    async def recall_one(self, event, session, message_id):
        if str(event.get_sender_id()) != str(self.config.get('owner_id')) or not self.fresh(event):
            raise ValueError('没有当前owner授权')
        data = await self.call(event, 'get_msg', message_id=int(message_id))
        if not isinstance(data, dict):
            raise ValueError('消息无法核实')
        sender = str((data.get('sender') or {}).get('user_id') or data.get('user_id') or '')
        if sender != str(event.get_self_id()):
            raise ValueError('只能撤回当前角色自己的消息')
        _, kind, target = session.split(':', 2)
        group = str(data.get('group_id') or '')
        if kind == 'GroupMessage':
            direct_owner_quote = self.owner_group_quote(event) == str(message_id) and str(event.get_group_id()) == target and (str(event.unified_msg_origin) == session)
            if group != target or (target not in self.groups() and (not direct_owner_quote)):
                raise ValueError('目标群不匹配')
        else:
            peer = str(data.get('target_id') or '')
            receipt = self.db.execute('SELECT 1 FROM sent_receipts WHERE session=? AND message_id=?', (session, str(message_id))).fetchone()
            if group or (peer != target and (not (not peer and receipt))):
                raise ValueError('目标私聊无法核实')
        await self.call(event, 'delete_msg', message_id=int(message_id), _verified_recall=session)
        self.db.execute('UPDATE sent_receipts SET recalled=1 WHERE session=? AND message_id=?', (session, str(message_id)))
        self.db.commit()

    def tarot_in_context(self, session, sender, source, received_at, text):
        recent = [body.strip().rstrip(TAROT_END) for body, in self.db.execute("SELECT text FROM messages WHERE session=? AND sender=? AND role='user' AND message_id<>? AND created BETWEEN ? AND ? ORDER BY created DESC LIMIT 12", (session, sender, source, received_at - 300, received_at + 1))]
        if text in TAROT_TYPE_FOLLOWUP and (not any((TAROT_TYPE_CONTEXT.fullmatch(body) for body in recent[:3]))):
            return False
        return any((TAROT_EXPLICIT.fullmatch(body) or TAROT_REQUEST.fullmatch(body) for body in recent))

    def observe_tarot(self, event, domain, session, sender, group, text):
        if not enabled('scheduled_command') or group != setting('scheduled_command.group_id','') or sender not in TAROT_RESULT_SENDERS or (not self.fresh(event)):
            return
        result = TAROT_RESULT_HEADER.match(text)
        if not result:
            return
        with self.db:
            known = self.db.execute("SELECT 1 FROM memories WHERE domain=? AND subject_type='group' AND subject_id=? AND field='tarot_command' AND active=1", (domain, group)).fetchone()
            if known:
                return
            source = self.db.execute("SELECT id,sender FROM messages WHERE domain=? AND session=? AND group_id=? AND role='user' AND name=? AND text=? AND created>=? AND created<=? ORDER BY created DESC LIMIT 1", (domain, session, group, result['name'], setting('scheduled_command.command',''), time.time() - 45, time.time())).fetchone()
            if not source:
                return
            now = time.time()
            self.db.execute("INSERT INTO memories(domain,subject_type,subject_id,field,kind,content,visibility,source_session,source_group,source_sender,source_message,confidence,created,updated) VALUES(?,'group',?,'tarot_command','profile',?,'public',?,?,?,?,0.95,?,?)", (domain, group, '群内抽塔罗可发送' + setting('scheduled_command.command',''), session, group, source[1], source[0], now, now))

    async def handle_tarot(self, event):
        """Route the owner's direct request to the known same-group draw bot."""
        group = str(event.get_group_id() or '')
        owner = str(self.config.get('owner_id') or '')
        if not enabled('scheduled_command') or group != setting('scheduled_command.group_id','') or not owner or str(event.get_sender_id()) != owner:
            return None
        components = getattr(event.message_obj, 'message', []) or []
        mentions = [str(getattr(part, 'qq', '')) for part in components if kind(part) == 'at']
        if mentions and mentions != [str(event.get_self_id())] or any((kind(part) not in {'at', 'plain'} for part in components)):
            return None
        text = ''.join((str(part.text) for part in components if kind(part) == 'plain')).strip().rstrip(TAROT_END)
        how = TAROT_HOW.fullmatch(text.rstrip('？?'))
        learn = TAROT_LEARN.fullmatch(text)
        if (how or learn) and self.fresh(event):
            known = self.db.execute("SELECT 1 FROM memories WHERE active=1 AND field='tarot_command' AND subject_type='group' AND subject_id=? AND source_group=? AND visibility='public' AND instr(content,?)>0 LIMIT 1", (group, group, TAROT_COMMAND)).fetchone()
            if known:
                return '记住了' if learn else '就发 ' + TAROT_COMMAND
            return '还没看到这个群用什么指令'
        if not (TAROT_EXPLICIT.fullmatch(text) or TAROT_FOLLOWUP.fullmatch(text) or TAROT_REQUEST.fullmatch(text)):
            return None
        source = str(getattr(event.message_obj, 'message_id', '') or '')
        if not source or not self.fresh(event):
            return ''
        session = str(event.unified_msg_origin)
        if not (TAROT_EXPLICIT.fullmatch(text) or (mentions and TAROT_REQUEST.fullmatch(text))):
            if not self.tarot_in_context(session, owner, source, float(event.message_obj.timestamp), text):
                return None
        with self.db:
            claim = self.db.execute('INSERT OR IGNORE INTO message_operations VALUES(?,?,?,?)', (session, source, '', time.time()))
        if claim.rowcount != 1:
            return ''
        try:
            result = await self.call(event, 'send_group_msg', group_id=int(group), message=[{'type': 'text', 'data': {'text': setting('scheduled_command.command','')}}])
        except Exception:
            return '这次没确认发出去'
        if not isinstance(result, dict) or not result.get('message_id'):
            return '这次没确认发出去'
        return ''

    async def handle(self, event):
        text = self.command_text(event)
        recognized = re.fullmatch('/?(?:(?:发群|发私聊)\\s+\\d+\\s+[\\s\\S]+|撤回\\s+\\d+\\s+[1-5]|(?:你)?(?:撤回|撤掉)(?:这条|一下)?[!！。]?)', text)
        message_id = str(getattr(event.message_obj, 'message_id', '') or '')
        if not recognized or not message_id or str(event.get_sender_id()) != str(self.config.get('owner_id')):
            return await self._handle(event)
        session = str(event.unified_msg_origin)
        existing = self.db.execute('SELECT response FROM message_operations WHERE session=? AND message_id=?', (session, message_id)).fetchone()
        if existing:
            return existing[0]
        self.db.execute('INSERT INTO message_operations VALUES(?,?,?,?)', (session, message_id, '这条指令已经提交过了，先核对结果，不重复操作', time.time()))
        self.db.commit()
        response = await self._handle(event)
        operation = re.fullmatch('/?(发群|发私聊)\\s+(\\d+)\\s+[\\s\\S]+', text)
        if operation and (not re.match('已发到群 |已私聊发给 ', response or '')):
            known = self.db.execute('SELECT 1 FROM dispatch_outcomes WHERE session=? AND source_id=?', (session, message_id)).fetchone()
            if not known:
                self.remember_outcome(event, 'group' if operation[1] == '发群' else 'private', operation[2], 'failed')
        try:
            self.db.execute('UPDATE message_operations SET response=? WHERE session=? AND message_id=?', (response, session, message_id))
            self.db.commit()
        except Exception:
            logging.getLogger(__name__).warning('Command result persistence deferred; native delivery result unchanged')
        return response

    async def _handle(self, event):
        text = self.command_text(event)
        send = re.fullmatch('/?发群\\s+(\\d+)\\s+([\\s\\S]+)', text)
        private_send = re.fullmatch('/?发私聊\\s+(\\d+)\\s+([\\s\\S]+)', text)
        batch = re.fullmatch('/?撤回\\s+(\\d+)\\s+([1-5])', text)
        quoted = bool(re.fullmatch('/?(?:你)?(?:撤回|撤掉)(?:这条|一下)?[!！。]?', text))
        if not (send or private_send or batch or quoted):
            return None
        if str(event.get_sender_id()) != str(self.config.get('owner_id')):
            return '这个操作只有菜菜能用'
        if not self.fresh(event):
            return '这是旧请求或缺少当前消息凭据，未执行，请重新发出指令'
        current = str(event.unified_msg_origin)
        platform = current.split(':', 1)[0]
        if private_send:
            if event.get_group_id():
                return '发私聊操作请在私聊里给我明确QQ号和原文'
            target, body = private_send.groups()
            if target not in {str(x) for x in self.config.get('private_user_ids', [])}:
                return '这个QQ还没开放私聊'
            if len(body) > 1000:
                return '这条太长了，缩短一点再发'
            if has_internal_protocol(body):
                return '这段包含内部调用标记，没有发送'
            try:
                result = await self.call(event, 'send_private_msg', user_id=int(target), message=[{'type': 'text', 'data': {'text': body}}])
                if not isinstance(result, dict) or not result.get('message_id'):
                    self.remember_outcome(event, 'private', target, 'uncertain')
                    return '没有拿到发送回执，先别重发，请对方核对一下'
                self.remember_outcome(event, 'private', target, 'sent', result['message_id'])
                return '已私聊发给 ' + target
            except Exception:
                self.remember_outcome(event, 'private', target, 'uncertain')
                return '这次没有确认私聊发出，先核对一下，不自动重发'
        if send:
            if event.get_group_id():
                return '发群操作请在私聊里给我明确群号和原文'
            group, body = send.groups()
            if group not in self.groups():
                return '这个群还没开放'
            if len(body) > 1000:
                return '这条太长了，缩短一点再发'
            try:
                result = await self.call(event, 'send_group_msg', group_id=int(group), message=[{'type': 'text', 'data': {'text': body}}])
                if not isinstance(result, dict) or not result.get('message_id'):
                    self.remember_outcome(event, 'group', group, 'uncertain')
                    return '没有拿到发送回执，先别重发，核对一下群里'
                self.remember_outcome(event, 'group', group, 'sent', result['message_id'])
                return '已发到群 ' + group
            except Exception:
                self.remember_outcome(event, 'group', group, 'uncertain')
                return '这次没有确认发出，先核对群里，不自动重发'
        if batch:
            if event.get_group_id():
                return '指定群号撤回请在私聊里操作'
            group, count = batch.groups()
            if group not in self.groups():
                return '这个群还没开放'
            session = platform + ':GroupMessage:' + group
            ids = [r[0] for r in self.db.execute('SELECT message_id FROM sent_receipts WHERE session=? AND recalled=0 ORDER BY created DESC LIMIT ?', (session, int(count)))]
            if not ids:
                return '还没有这个群的发送回执，请引用要撤回的那条消息'
        else:
            reply = self.reply_component(event)
            if not reply:
                return '引用要撤回的消息再说“撤回”，或私聊发“撤回 群号 条数”'
            ids = [str(reply.id)]
            session = current
        success = 0
        for message_id in ids:
            try:
                await self.recall_one(event, session, message_id)
                success += 1
            except Exception:
                pass
        if success == len(ids):
            return ''
        if success:
            return '撤回了' + str(success) + '条，另外几条失败了，可能超过平台允许的时间'
        return '没撤回成功，可能超过允许时间，或引用的不是我自己的消息'
