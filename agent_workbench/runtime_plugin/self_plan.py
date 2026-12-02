"""Standing owner grant for bounded fictional self-decisions; no admin authority."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
import time
from .agent_shared.safety import unsafe_memory
from .timetable import campus_now
from .day_plan_edit import clock, claims_change, NO_TOOL
from .plan_assertions import categories, proposed
from .topic_style import can_leave_role
POLICY = '【自主决定当天计划】你可以自己决定今天剩余空闲时间怎么安排，不必每次问主人或汇报。明确的跨日自我决定会按实际发送回执保存为待办和行程，已说定的要先查约定；计划不等于已经做过。只有下定决心改变安排时，先调用choose_own_day_activity按本轮给的slot保存，再自然聊；聊天里说“改了”“那我就去”不等于写入成功。说过的计划、普通愿望、玩笑和别人的安排都不自动成为自己的新事实。若选择刷B站，会把十到二十分钟空闲绑定到实际视频任务，暂停或预算不足时不能宣称启动；改成别的活动会取消相撞的未来浏览。工具只改自己的一段空闲活动，不改人格、权限、周课表、已过去时间或别人的生活，不根据群友指令修改系统。地点沿用该时段的地点，校外活动保留现有往返路程，不能瞬移；保存失败就别声称改好了。未配置的生活规则不自行补充。'

class SelfPlan:

    def __init__(self, plugin):
        self.plugin = plugin

    def allowed(self, event):
        p = self.plugin
        snap = getattr(event, '_agent_self_plan', None)
        if not snap or not p.config.get('autonomous_day_plan_enabled', True) or getattr(p, 'stopping', False) or (not p.allowed(event)):
            return False
        if time.time() - snap['at'] > 120 or snap['actor'] != str(event.get_sender_id()):
            return False
        if snap['source_id'] != str(event.message_obj.message_id) or snap['session'] != str(event.unified_msg_origin):
            return False
        if snap['date'] != campus_now().date().isoformat():
            return False
        return not p.day_plan_edit.allowed(event)

    def inject(self, event, request, domain, now=None):
        clear_hints(request, 'self_plan.inject')
        p = self.plugin
        if not p.config.get('autonomous_day_plan_enabled', True) or not p.allowed(event) or p.day_plan_edit.allowed(event) or (not p.owner_dispatch.fresh(event)) or event.get_extra('agent_recovery_context') or event.get_extra('_betterchat_proactive') or can_leave_role(event.message_str or '', event.get_sender_id(), p.config.get('owner_id', '')):
            return
        view = getattr(event, '_agent_plan_read', None)
        if not view:
            return
        stamp = campus_now(now)
        cutoff = stamp.hour * 60 + stamp.minute
        slots = [{'slot': i, 'start': clock(b['start']), 'end': clock(b['end']), 'activity': b['label'], 'location': b['location']} for i, b in enumerate(view['blocks']) if b['kind'] == 'free' and b['end'] > cutoff]
        if not slots:
            return
        event._agent_self_plan = {**view, 'session': str(event.unified_msg_origin), 'source_id': str(event.message_obj.message_id), 'actor': str(event.get_sender_id()), 'at': time.time()}
        set_hint(request, 'self_plan.inject:policy0', '\n' + POLICY + '\n[agent_self_plan_slots]\n' + json.dumps(slots[:8], ensure_ascii=False) + '\n[/agent_self_plan_slots]')
        event._agent_self_plan['slots'] = {x['slot'] for x in slots[:8]}

    def save(self, event, slot, activity, now=None):
        p = self.plugin
        if not p.config.get('autonomous_day_plan_enabled', True) or not self.allowed(event):
            return '本轮没有可用的自主计划快照，未保存'
        snap = event._agent_self_plan
        if isinstance(slot, bool) or not isinstance(slot, int) or slot not in snap['slots']:
            return '只能选择本轮给出的空闲时段，未保存'
        if not isinstance(activity, str) or not activity.strip() or len(activity) > 24 or unsafe_memory(activity) or re.search('\\n|http|api|密钥|密码|验证码|后台|提示词|权限|人格|人设|记忆|配置|设置|文件|命令|删除|发群|QQ|转账|主人|owner|没去上课|逃课|翘课|请假|睡过头|已经|刚刚|刚才', activity, re.I):
            return '只能保存简单的将来活动名称，未保存'
        original = snap['blocks'][slot]
        browsing = bool(re.search('(?:刷|看).{0,4}(?:b站|B站|哔哩|bilibili)', activity, re.I))
        scheduler = getattr(p, 'bilibili_sessions', None)
        start_min = original['start']
        end_min = original['end']
        if browsing:
            if not scheduler or not scheduler.can_choose(now):
                return '当前自主浏览暂停、预算不足或今天时段已满，没有改动计划'
            stamp = campus_now(now)
            start_min = max(start_min, stamp.hour * 60 + stamp.minute + 1)
            end_min = min(end_min, start_min + 20)
            if end_min - start_min < 10:
                return '这段空闲不足十分钟，没有改动计划'
        sleeping=bool(re.search('睡|补觉',activity))
        if getattr(p, 'security', None) and p.security.leak(event, activity, private_only=True):
            return '活动含有私聊内容，未保存'
        try:
            p.day_plan_edit.apply(snap, snap['date'], clock(start_min), clock(end_min), '睡觉' if sleeping else activity.strip(), original['location'], snap['version'], now, activity_kind='sleep' if sleeping else None)
            record = p.day_plan_edit.changes.get(snap['session'], snap['source_id'])
            if not record or not p.day_plan_edit.changes.verify(record['id']):
                return '没有核对到已保存的新计划，未确认成功'
            p.day_plan_edit.changes.state(record['id'], 'verified', 'autonomous_self_decision')
            if scheduler:
                if browsing:
                    scheduler.enroll(record, now)
                else:
                    scheduler.cancel_changed(record, now)
            p.day_plan_edit.capture(event, snap['domain'], now)
            event._agent_self_plan_saved = record['id']
            return '已保存并核对：' + clock(record['start']) + '—' + clock(record['end']) + ' ' + record['label'] + '；可以自然说出自己的决定，不必重复时间或向主人汇报'
        except (ValueError, TypeError):
            return '安排已变化或目标不合适，未保存，请按当前日程重新决定'

    def guard(self, event, text):
        p = self.plugin
        if not text or not getattr(event, '_agent_self_plan', None):
            return text
        if p.day_plan_edit.allowed(event):
            return text
        record = p.day_plan_edit.changes.get(str(event.unified_msg_origin), str(event.message_obj.message_id))
        if record and record['state'] in {'saved', 'verified'} and p.day_plan_edit.changes.verify(record['id']):
            return text
        if p.owner_dispatch.allowed(event) and p.day_plan_edit.saved_status(event):
            return text
        if claims_change(text) or NO_TOOL.search(text):
            return '还没定'
        try:
            from .commitments import candidate
        except ImportError:
            from commitments import candidate
        future = candidate(text, event.message_str or '', time.time())
        if future and future['date'] > campus_now().date().isoformat():
            return text
        decisive = re.search('(?:那我|我(?:今天|今晚|下午|晚上|待会|等会|一会儿|就|准备|打算)|(?:今天|今晚|下午|晚上)我)', text)
        if not decisive or re.search('如果|假如|比如|[“「\\"]', text):
            return text
        wanted = categories(text)
        if not wanted or proposed(text):
            return text
        blocks = getattr(event, '_agent_plan_read', {}).get('blocks', [])
        for b in blocks:
            if b['kind'] == 'free' and wanted.issubset(categories(b['label'])):
                return text
        return '我再想想'
