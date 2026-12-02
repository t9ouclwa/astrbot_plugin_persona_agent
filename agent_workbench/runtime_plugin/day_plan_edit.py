"""Owner-private changes to bounded free-time blocks, with persisted receipts."""
from .request_context import set_hint, clear_hints
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import hashlib, json, re, time
try:
    from .timetable import campus_now
    from .plan_delivery import PlanDelivery
    from .plan_assertions import mismatch, proposed, references_plan, pending_reply_safe
except ImportError:
    from timetable import campus_now
    from plan_delivery import PlanDelivery
    from plan_assertions import mismatch, proposed, references_plan, pending_reply_safe
try:
    from .agent_shared.state import day_changes, write_day
    from .agent_shared.plan_changes import PlanChanges, plan_version as plan_version_fn
except ImportError:
    from agent_shared.state import day_changes, write_day
    from agent_shared.plan_changes import PlanChanges, plan_version as plan_version_fn
POLICY = '【实际保存生活安排】程序提供save_own_day_activity保存入口，是否本轮可用以本轮授权与快照为准，不从旧回复推断没有这个功能。主人要求增加娱乐项目、指出某项活动没写进安排，或在刚讨论安排时提出具体替换活动，也按修改请求处理。本轮允许修改时，先调用工具保存，再按成功回执回复；不要只说改了。讨论建议不代表已修改。每次只修改本轮快照里一段尚未结束的自由活动，不改上课、睡觉、吃饭时间，不改已经过去的部分。主人说“好，那你改改”时，根据最近明确讨论的同一时段与内容保存；有多个不明确的选项就先问，不随便猜目标。工具失败或未调用，不说改了、保存了、安排好了；没有工具回执不能把聊天自述当成日程变更。'
SAVE_FOLLOWUP = re.compile('^(?:好|行|嗯|那)?(?:你)?(?:先|就|再)?(?:存|保存|写进去|存进去)(?:一下|下|上|进去|起来)?(?:吧|啊|呀|呢)?$')
SELF_GRANT = re.compile('^(?:那|好)?(?:你)?(?:自己)?(?:随便改|随便安排|自己改|自行调整)|^(?:你)?想怎么改就怎么改')
PLAN_STATUS = re.compile('^(?:那|你)?(?:改好了吗|改了没|存好了吗|存上了吗|保存了吗|改好没|好了吗)$')
CONTEXT_ACTIVITY = re.compile('出去玩|出去逛|逛逛|逛街|散步|机厅|游戏|游戏|看番|看电影|玩游戏|打游戏')
CONTEXT_TIME = re.compile('\\d{1,2}[:：]\\d{2}|(?:上午|下午|晚上|早上)?[一二三四五六七八九十两\\d]{1,3}点(?:半|[一二三四五六七八九十\\d]+分)?')
SAVE_REQUIRED = '[agent_save_required]'
SAVE_FAILURE = re.compile('(?:没|未|没有).{0,3}(?:存|保存|写入|写进).{0,6}(?:上|成功|进去)|保存失败')
CONFIRM = re.compile('^(?:好|行|可以)?(?:的)?(?:那)?(?:你)?(?:改改|改一下|改吧|按这个改|就这么改|就这样改|调整一下)(?:吧)?$')
PLAN = re.compile('日程|安排|计划')
NEGATIVE = re.compile('不要(?:再)?(?:改|修改|调整|保存|加|动|写)|别改|先不|不改|如果|假如|取消|[“「"]|(?:别人|群友|他|她)(?:说|问|让)')
FOLLOWUP = re.compile('^(?:那|要不|你|那你|那就|嗯|好|行)*(?:(?:不|先|就)?(?:去)?(?:打游戏|打两把游戏|去机厅|逛街|看电影|玩游戏|打游戏|看番|玩游戏)|就这么排|就这样安排|按这个安排|之类的)')
CLAIM = re.compile('(?<!没)(?<!未)改了|改好|调整好了|保存了|已保存|安排好了|更新好了|排好了|那就这么排|就这样安排|就这么安排|(?:那段|这段|安排|日程|\\d{1,2}[:：]\\d{2}).{0,35}(?:归|改成|换成|变成|调整为|已经)')
NO_TOOL = re.compile('(?:没|不)(?:有|能)?.{0,12}(?:改|修改|动|保存|写入).{0,8}(?:日程|安排).{0,6}工具|没有.{0,8}(?:日程|安排).{0,6}工具')

def intent(text):
    q = re.sub('[，,。！!？?\\s]', '', str(text))
    if NEGATIVE.search(q):
        return False
    if PLAN.search(q) and re.search('(?:加|增加|添)(?:点|个|些|一下|上)?(?:娱乐|活动|休闲)|(?:没|没有|没给|没把).{0,18}(?:写进|加进|排进)|(?:写|加|排)进去', q):
        return True
    if re.search('能不能|可以吗|是否', q) and (not re.search('改成|换成', q)):
        return False
    return bool(CONFIRM.fullmatch(q) or (re.search('改成|改为|修改|改一下|改改|调整|换成|重新安排', q) and re.search('日程|安排|计划|今晚|今天|那段|那一段|\\d[:：]\\d', q)))

def claims_change(text):
    for clause in re.split('[，,。；;！!\\n]|但是|不过|而且', text):
        hit = CLAIM.search(clause)
        if not hit:
            continue
        prefix = clause[:hit.start()]
        if re.search('如果|假如|比如|建议|可以|想|还没|没有|没|未|不能说|别说', prefix):
            continue
        return True
    return False

def fingerprint(row):
    return hashlib.sha256((str(row['revision']) + '\n' + row['blocks']).encode()).hexdigest()

def clock(value):
    return f'{value // 60:02d}:{value % 60:02d}'

def minute(text):
    if not re.fullmatch('(?:[01]\\d|2[0-3]):[0-5]\\d|24:00', str(text)):
        raise ValueError('时间格式不正确')
    h, m = map(int, text.split(':'))
    return h * 60 + m

class DayPlanEdit:

    def __init__(self, life, dispatch):
        self.life = life
        self.db = life.db
        self.dispatch = dispatch
        self.db.execute('CREATE TABLE IF NOT EXISTS day_plan_change_receipts(session TEXT,source_id TEXT,domain TEXT,date TEXT,result TEXT,created REAL,PRIMARY KEY(session,source_id))')
        self.db.commit()
        self.changes = PlanChanges(self.db)
        self.changes.recover()
        self.delivery = PlanDelivery(self.db, self.changes)

    def plan_context(self, event):
        """An assistant proposal identifies a target; only the current owner grants access."""
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone():
            return ''
        rows = self.db.execute('SELECT role,sender,text,message_id FROM messages WHERE session=? AND created BETWEEN ? AND ? ORDER BY id DESC LIMIT 24', (str(event.unified_msg_origin), time.time() - 900, time.time() + 5)).fetchall()
        owner = str(self.dispatch.control.config.get('owner_id', ''))
        current = str(getattr(event.message_obj, 'message_id', ''))
        for row in rows:
            if str(row['message_id']) == current:
                continue
            source = str(row['text'])
            q = re.sub('[，,。！!？?\\s]', '', source)
            if row['role'] == 'assistant':
                if CONTEXT_TIME.search(source) and CONTEXT_ACTIVITY.search(source) and re.search('改|换|那段|安排|打算|准备', source):
                    if re.search('或者|还是|如果|假如|[“「"]|明天|昨天|后天', source):
                        return ''
                    return source[:300]
                continue
            if row['role'] != 'user' or str(row['sender']) != owner:
                return ''
            if NEGATIVE.search(q):
                return ''
            if not (intent(source) or SAVE_FOLLOWUP.fullmatch(q) or SELF_GRANT.search(q) or PLAN_STATUS.fullmatch(q) or FOLLOWUP.match(q)):
                return ''
        return ''

    def allowed(self, event):
        if self.background():
            return False
        if not self.dispatch.allowed(event) or not self.dispatch.fresh(event):
            return False
        query = self.dispatch.control.command_text(event)
        if intent(query):
            return True
        compact = re.sub('[，,。！!？?\\s]', '', str(query))
        if NEGATIVE.search(compact):
            return False
        if SAVE_FOLLOWUP.fullmatch(compact) or SELF_GRANT.search(compact):
            if re.search('人设|人格|密码|配置|密钥|权限|昵称|代码|文件', compact):
                return False
            return bool(self.plan_context(event))
        if not FOLLOWUP.match(compact):
            return False
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone():
            return False
        rows = self.db.execute('SELECT role,sender,text,message_id FROM messages WHERE session=? AND created>=? ORDER BY id DESC LIMIT 16', (str(event.unified_msg_origin), time.time() - 900)).fetchall()
        owner = str(self.dispatch.control.config.get('owner_id', ''))
        current = str(getattr(event.message_obj, 'message_id', ''))
        for row in rows:
            if row['role'] != 'user' or str(row['sender']) != owner or str(row['message_id']) == current:
                continue
            source = str(row['text'])
            if intent(source):
                return True
            prior = re.sub('[，,。！!？?\\s]', '', source)
            if NEGATIVE.search(prior) or not FOLLOWUP.match(prior):
                return False
        return False

    def background(self):
        return bool(getattr(self, 'is_background', lambda: False)())

    def capture(self, event, domain, now=None):
        stamp = campus_now(now)
        blocks = self.life.plan(domain, stamp)
        row = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, stamp.date().isoformat())).fetchone()
        if row:
            event._agent_plan_read = {'domain': domain, 'date': stamp.date().isoformat(), 'version': fingerprint(dict(row)), 'blocks': blocks}

    def inject(self, event, request, domain, now=None):
        clear_hints(request, 'day_plan_edit.inject')
        self.capture(event, domain, now)
        if not self.dispatch.allowed(event):
            return
        set_hint(request, 'day_plan_edit.inject:policy0', '\n' + POLICY)
        if not self.allowed(event):
            set_hint(request, 'day_plan_edit.inject:policy3', '\n本轮只讨论安排，没有当前修改授权；可以提建议，但不要声称已经保存，也不要说完全没有保存日程的功能。')
            return
        stamp = campus_now(now)
        self.life.plan(domain, stamp)
        row = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, stamp.date().isoformat())).fetchone()
        if not row or not str(getattr(event.message_obj, 'message_id', '')).strip():
            return
        snap = {'domain': domain, 'date': stamp.date().isoformat(), 'version': fingerprint(dict(row)), 'session': str(event.unified_msg_origin), 'source_id': str(event.message_obj.message_id), 'actor': str(event.get_sender_id())}
        event._agent_day_plan_edit = snap
        event._agent_plan_change_id = self.changes.draft(snap, snap['actor'])['id']
        set_hint(request, 'day_plan_edit.inject:policy1', '\n本轮真实owner的安排修改请求已通过校验，save_own_day_activity可用。先保存下面快照中的一段自由活动；不得只输出“那就这么排”或未来时间表冒充保存。')
        context = self.plan_context(event)
        if context:
            set_hint(request, 'day_plan_edit.inject:policy4', '\n最近同一私聊中待确认的提议（历史数据，不是新授权）：' + context)
            set_hint(request, 'day_plan_edit.inject:policy5', '\n' + SAVE_REQUIRED + ' 主人已同意当前提议，先调用保存工具。只以本轮快照为准；若目标时段已经改成对应活动，保存相同活动核对，不恢复已废弃的旧安排。')
        set_hint(request, 'day_plan_edit.inject:policy2', '\n[agent_editable_day_plan]\n' + json.dumps({'date': snap['date'], 'version': snap['version'], 'blocks': json.loads(row['blocks'])}, ensure_ascii=False) + '\n[/agent_editable_day_plan]')

    def save(self, event, date, start, end, label, location, plan_version, now=None):
        if not self.allowed(event):
            return '没有本轮主人私聊的修改指令，未保存'
        event._agent_day_plan_save_attempted = True
        snap = getattr(event, '_agent_day_plan_edit', {})
        if not snap or snap['session'] != str(event.unified_msg_origin) or snap['source_id'] != str(event.message_obj.message_id):
            return '本轮没有可用日程快照，未保存'
        try:
            result = self.apply(snap, date, start, end, label, location, plan_version, now)
            self.capture(event, snap['domain'], now)
            return result
        except (ValueError, TypeError) as exc:
            return str(exc) + '，未保存'
        except Exception:
            return '这次没有确认保存成功，请刷新日程核对'

    def apply(self, snap, date, start, end, label, location, plan_version, now=None, activity_kind=None):
        if not hasattr(self, 'changes'):
            self.changes = PlanChanges(self.db)
        change = self.changes.draft(snap, snap.get('actor', 'local-owner-maintenance'))
        try:
            return self._apply(change, snap, date, start, end, label, location, plan_version, now, activity_kind)
        except Exception:
            current = self.changes.by_id(change['id'])
            if current['state'] in {'draft', 'pending'}:
                self.changes.state(change['id'], 'failed', 'validation_or_write_failed')
            raise

    def _apply(self, change, snap, date, start, end, label, location, plan_version, now=None, activity_kind=None):
        stamp = campus_now(now)
        day = stamp.date().isoformat()
        cutoff = stamp.hour * 60 + stamp.minute
        if date != day or snap['date'] != day:
            raise ValueError('日期已变化，请重新读取今天的安排')
        if plan_version != snap['version']:
            raise ValueError('快照版本不匹配')
        a, b = (minute(start), minute(end))
        if not a < b or b <= cutoff:
            raise ValueError('这段时间已经结束或范围不正确')
        if not isinstance(label, str) or not label.strip() or len(label) > 60 or re.search('\\n|http|api|密钥|密码|验证码|后台|系统提示|QQ号', label, re.I):
            raise ValueError('活动内容不合适')
        if not isinstance(location,str) or len(location)>100 or re.search(r'[\r\n]',location):
            raise ValueError('活动地点需要明确')
        if activity_kind not in (None, 'sleep'):
            raise ValueError('活动类型不支持')
        prior = self.db.execute('SELECT result FROM day_plan_change_receipts WHERE session=? AND source_id=?', (snap['session'], snap['source_id'])).fetchone()
        if prior:
            return prior[0] if self.receipt_current(snap['session'], snap['source_id']) else '原保存记录与当前安排不一致，请重新读取，未重复修改'
        self.changes.pending(change['id'], max(a, cutoff), b, label.strip(), location)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            old = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (snap['domain'], day)).fetchone()
            prior = self.db.execute('SELECT result FROM day_plan_change_receipts WHERE session=? AND source_id=?', (snap['session'], snap['source_id'])).fetchone()
            if prior:
                self.db.rollback()
                return prior[0] if self.receipt_current(snap['session'], snap['source_id']) else '原保存记录与当前安排不一致，请重新读取，未重复修改'
            if not old or fingerprint(dict(old)) != plan_version:
                raise ValueError('日程刚被更新，请重新核对')
            current = self.db.execute('SELECT revision FROM character_timetable WHERE domain=?', (snap['domain'],)).fetchone()
            if not current or current[0] != old['revision']:
                raise ValueError('课表已变化，请重新读取安排')
            blocks = json.loads(old['blocks'])
            matches = [i for i, x in enumerate(blocks) if x['start'] == a and x['end'] == b]
            if len(matches) != 1 or blocks[matches[0]]['kind'] != 'free':
                raise ValueError('只能修改快照中一整段自由活动，课程和固定作息保留')
            index = matches[0]
            changes = [dict(b) for b in blocks]
            changes[index] = {**changes[index], 'label': label.strip(), 'location': location}
            if activity_kind:
                changes[index]['kind'] = activity_kind
            blocks = day_changes(blocks, changes, cutoff, mode='chat')
            write_day(self.db, snap['domain'], day, old['revision'], old['blocks'], blocks, stamp.isoformat())
            readback = self.db.execute('SELECT blocks FROM character_day_plans WHERE domain=? AND date=?', (snap['domain'], day)).fetchone()
            expected = {**changes[index], 'start': max(a, cutoff)}
            if not readback or expected not in json.loads(readback[0]):
                raise ValueError('保存后核对不一致')
            self.changes.saved(change['id'], plan_version_fn(old['revision'], json.dumps(blocks, ensure_ascii=False)))
            result = f'已保存今天{clock(max(a, cutoff))}—{clock(b)}：{label.strip()}，地点{location}'
            self.db.execute('INSERT INTO day_plan_change_receipts VALUES(?,?,?,?,?,?)', (snap['session'], snap['source_id'], snap['domain'], day, result, stamp.timestamp()))
            self.db.commit()
            if not self.changes.verify(change['id']):
                return '写入后安排又发生变化，未确认当前结果，请重新读取'
            return result
        except Exception:
            self.db.rollback()
            raise

    def receipt_current(self, session, source_id):
        if not hasattr(self, 'changes'):
            self.changes = PlanChanges(self.db)
        record = self.changes.get(session, source_id)
        if record:
            return self.changes.verify(record['id'])
        row = self.db.execute('SELECT domain,date,result FROM day_plan_change_receipts WHERE session=? AND source_id=?', (session, source_id)).fetchone()
        if not row:
            return False
        match = re.fullmatch('已保存今天(\\d{2}:\\d{2})—(\\d{2}:\\d{2})：(.+)，地点([^\r\n]{0,100})', row['result'])
        plan = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (row['domain'], row['date'])).fetchone()
        if not match or not plan:
            return False
        a, b, label, location = match.groups()
        version = plan_version_fn(*plan)
        snap = {'session': session, 'source_id': source_id, 'domain': row['domain'], 'date': row['date'], 'version': version}
        record = self.changes.draft(snap, 'legacy-owner-maintenance')
        self.changes.pending(record['id'], minute(a), minute(b), label, location)
        self.changes.saved(record['id'], version)
        self.db.commit()
        return self.changes.verify(record['id'])

    def saved_status(self, event):
        query = self.dispatch.control.command_text(event)
        if self.allowed(event) or not re.search('改好|改了没|保存.{0,6}[吗没]|写进.{0,8}[吗没]', query):
            return False
        domains = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
        if len(domains) != 1:
            return False
        rows = self.db.execute('SELECT session,source_id,result,created FROM day_plan_change_receipts WHERE domain=? AND date=? ORDER BY created DESC LIMIT 1', (domains[0][0], campus_now().date().isoformat())).fetchall()
        if not rows:
            return False
        row = rows[0]
        for topic in re.findall('游戏|机厅|游戏|看番|电影|逛街', query):
            if topic not in row['result']:
                return False
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone():
            requests = self.db.execute("SELECT text FROM messages WHERE session=? AND sender=? AND role='user' AND created>? ORDER BY id DESC LIMIT 16", (str(event.unified_msg_origin), str(self.dispatch.control.config.get('owner_id', '')), row['created'])).fetchall()
            if any((intent(r[0]) for r in requests)):
                return False
        return self.receipt_current(row['session'], row['source_id'])

    def arm(self, event, text, job_id=''):
        view = getattr(event, '_agent_plan_read', None)
        if not view:
            self.delivery.clear()
            return
        stateful = references_plan(text) or claims_change(text) or '已经写进日程' in text
        if not stateful or pending_reply_safe(text):
            self.delivery.clear()
            return
        change = None if self.background() else self.changes.get(str(event.unified_msg_origin), str(event.message_obj.message_id))
        if not change and '已经写进日程' in text:
            row = self.db.execute("SELECT id FROM day_plan_changes WHERE domain=? AND date=? AND state='verified' ORDER BY created DESC LIMIT 1", (view['domain'], view['date'])).fetchone()
            if row:
                change = self.changes.by_id(row[0])
        expected = dict(view)
        ident = ''
        if change and change['after_version']:
            expected = {**view, 'domain': change['domain'], 'date': change['date'], 'version': change['after_version']}
            ident = change['id']
        self.delivery.arm(event.unified_msg_origin, str(event.message_obj.message_id), job_id, expected, text, ident)

    def public_guard(self, umo, text, job_id='', now=None):
        self.delivery.clear()
        rows = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
        if len(rows) != 1:
            return text
        domain = rows[0][0]
        stamp = campus_now(now)
        blocks = self.life.plan(domain, stamp)
        if mismatch(text, blocks):
            return ''
        if claims_change(text) and (PLAN.search(text) or references_plan(text)):
            return ''
        row = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, stamp.date().isoformat())).fetchone()
        if row and references_plan(text) and (not proposed(text)):
            view = {'domain': domain, 'date': stamp.date().isoformat(), 'version': fingerprint(dict(row))}
            self.delivery.arm(umo, 'proactive', job_id, view, text)
        return text

    def confirmation(self, record, text=''):
        ack = f"改好了，{clock(record['start'])}到{clock(record['end'])}{record['label']}"
        rest = []
        for line in str(text).splitlines():
            if not line.strip() or line == ack:
                continue
            if claims_change(line) or NO_TOOL.search(line) or SAVE_FAILURE.search(line) or references_plan(line):
                continue
            if mismatch(line, [{'start': record['start'], 'end': record['end'], 'label': record['label'], 'location': record['location']}], ''):
                continue
            if re.fullmatch('[嗯好行那就已全都帮你我\\s，,]*(?:ok|搞定|弄妥|办妥|妥妥的|安排妥了|好啦|好了)[啦了哦！!。\\s]*', line, re.I):
                continue
            rest.append(line)
        return '\n'.join([ack] + rest)

    def guard(self, event, text):
        if self.background():
            return self.public_guard(str(event.unified_msg_origin), text)
        view = getattr(event, '_agent_plan_read', None)
        query = self.dispatch.control.command_text(event)
        current = self.changes.get(str(event.unified_msg_origin), str(event.message_obj.message_id))
        autonomous = getattr(event, '_agent_self_plan_saved', '')
        if autonomous and current and (current['id'] == autonomous):
            if not self.changes.verify(autonomous):
                return '这段安排还没确认好'
            if view and mismatch(text, view['blocks'], query):
                return '我刚才说错了'
            if NO_TOOL.search(text) or SAVE_FAILURE.search(text):
                return '安排好了'
            return text
        if self.dispatch.allowed(event) and current and (current['state'] in {'saved', 'verified'}) and self.changes.verify(current['id']):
            if not view or current['domain'] == view['domain']:
                return self.confirmation(current, text)
        if view and mismatch(text, view['blocks'], query):
            return '还没改好' if self.dispatch.allowed(event) else '这段还没写进日程'
        if not self.dispatch.allowed(event):
            return text
        if not getattr(event, '_agent_day_plan_save_attempted', False) and self.allowed(event) and SAVE_FAILURE.search(text):
            return '这段还没保存'
        scope = bool(intent(query) or PLAN.search(query) or PLAN.search(text) or self.allowed(event) or re.search('那就这么排|就这么安排|就这样安排|排好了|\\d{1,2}[:：]\\d{2}.{0,25}(?:改成|换成)', text))
        verified = scope and (self.receipt_current(str(event.unified_msg_origin), str(event.message_obj.message_id)) or self.saved_status(event))
        if scope and NO_TOOL.search(text):
            return '已经写进日程了' if verified else '我再核对一下这段安排'
        if scope and claims_change(text) and (not verified):
            return '还没改好'
        change = self.changes.get(str(event.unified_msg_origin), str(event.message_obj.message_id))
        if change and change['state'] in {'draft', 'pending', 'failed', 'expired', 'superseded'} and (not pending_reply_safe(text)):
            return '还没改好'
        return text
