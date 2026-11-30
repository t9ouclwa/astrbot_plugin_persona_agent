"""Receipt-backed public self-action continuity, without private causes or raw chats."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json, re, time
try:
    from .timetable import campus_now
except ImportError:
    from timetable import campus_now
RULE = '【生活叙述的连续性】同一段行动有开始、进行、结束，跨群和时间流逝后仍是同一段。之前已经说在回宿舍的路上，过了半小时不能又像刚离开图书馆一样重新开场；“刚”“正在”“还在”必须和实际经过时间、近期已发自述及当前日程对应。普通校园短途不能无限停在路上，没有新安排或新事件不要重开同一段出发剧情。日程仍在图书馆读书时，不为了主动聊天编成正在回宿舍。主动发话缺少可靠生活依据时就不写出行、到达、天气气味等场景细节；不为凑生活感新增剧情。被指出前后矛盾时简短承认说错，不临时补绕路、买东西、碰到同学等没记录的理由。角色计划不是已完成事实，发出的自述也只代表角色说过，不是现实行动证明；不说明来源群或私聊原因。'
PLACES = '图书馆|自习室|宿舍|寝室|教室|食堂'
DEPART = re.compile('^\\s*(?:我)?(?:刚刚|刚才|刚|才刚)(?:从)?(?:走出|出了?|离开)(' + PLACES + ')|^\\s*(?:我)?(?:刚刚|刚才|刚)(?:从)(' + PLACES + ')(?:出来|走出来|离开)')
TRAVEL = re.compile('^\\s*(?:我)?(?:现在|这会儿|这会|正在|正|还)?(?:在)?(?:往|朝|向)(' + PLACES + ')(?:走|赶|去)|^\\s*(?:我)?(?:现在|这会儿|正在|正|还)?(?:在)?回(宿舍|寝室)(?:的路上|路上|走|呢|了|$)')
ARRIVE = re.compile('^\\s*(?:我)?(?:刚刚|刚|已经|终于|总算)?(?:回到|到了|到达|到)(' + PLACES + ')(?:了|啦|呢|$)')
CURRENT = re.compile('^\\s*(?:我)?(?:现在|这会儿|这会|正在|正|还)?(?:在|待在|窝在|躺在)(' + PLACES + ')')
SKIP = re.compile('如果|假如|比如|昨天|前天|以前|明天|准备|打算|想去|想回|等会|待会|一会儿|[“「\\"]|你|他|她|群友|保密|秘密|别告诉|回.{0,8}再')
DONE_ARRIVAL = re.compile('(?:回到|到了?|回了?|进了)(?:了)?(?P<place>宿舍|寝室|食堂|图书馆|自习室|教室)|(?:已经|早就|早|都|刚|刚刚|刚才|总算|终于)(?:已经)?回去(?:了|有一会)')
DONE_ACTIVITY = re.compile('(?:看(?:了|过)?(?:一圈|了一遍)|逛(?:了)?一圈|绕(?:了)?(?:点路|路)|磨蹭(?:了)?(?:一)?会(?:儿)?|耽搁(?:了)?(?:一)?会(?:儿)?|买(?:了|到|好)|吃(?:完|过|了|的(?:是)?(?=.{1,12}$))|喝(?:了|完)|打(?:了|完)(?:两把|几把|一把|游戏|游戏)|写(?:完|好了)|读完|看完(?!网页|资料|文档|链接|链接了)|去过(?:食堂|图书馆|自习室|教室)|收拾完|睡醒|起床了)(?:了)?')
OTHER = re.compile('^(?:你|他|她|别人|群友)|^(?:假如|要是|如果|比如|例如|还没|没|不一定|没能|打算|计划|等会|准备|想)')
MEAL_QUESTION = re.compile('(?:吃|晚饭|早饭|午饭|食堂)')
PAST_MEAL = re.compile('(?:刚|已经).{0,8}吃|吃了|吃过|吃的是')
TRIP_QUESTION = re.compile('路上|回宿舍|回寝室|到宿舍|到寝室')
TRIP_AT_DESTINATION = re.compile('^\\s*(?:我)?(?:现在|这会儿|早就|已经|都)?(?:正在|还)?在(?:宿舍|寝室)(?:里|呢|了|呀|啊)?(?:$|[。！!，,])')
TRIP_CHALLENGE = re.compile('半.{0,2}小时|这么(?:久|大)|怎么还|矛盾|不合理')
EVIDENCE_RULE = '已过的日程和发言回执都不证明事情做完。先看当轮日程及已确认记忆；没有对应证据，吃饭只说打算或菜没定。没确认到宿舍就别说已经到，也别编看过菜或绕路。'

def completion_claims(text):
    for clause in re.split('[，,。！？?!；;\\n]+', text):
        value = clause.strip()
        if not value or OTHER.search(value) or re.search('[“”「」"]|(?:还没|没|不曾).{0,3}(?:到|吃|看|买|回|打|绕)|(?:吗|么|没有)$', value):
            continue
        arrival = DONE_ARRIVAL.search(value)
        if arrival and re.search('了|有一会|早|刚|已经|总算|终于', value):
            yield ('arrival', place(arrival['place']) if arrival['place'] else '')
        activity = DONE_ACTIVITY.search(value)
        if activity:
            action = value[activity.start():]
            yield ('activity', re.sub('(?:啦|呢|呀|吧|啊)$', '', action))

def place(value):
    return '宿舍' if value == '寝室' else '图书馆' if value == '自习室' else value

def action(text):
    found = {}
    for clause in re.split('[，,。！!？?；;\\n]+', str(text)):
        if SKIP.search(clause):
            continue
        for kind, pattern in [('travel', TRAVEL), ('depart', DEPART), ('arrive', ARRIVE), ('stay', CURRENT)]:
            match = pattern.search(clause)
            if match:
                location = next((x for x in match.groups() if x))
                if kind == 'depart':
                    found['origin'] = place(location)
                elif kind in {'travel', 'arrive', 'stay'}:
                    found['destination'] = place(location)
                if not found.get('stage') or kind == 'travel':
                    found['stage'] = kind
                break
    if 'stage' not in found:
        return None
    return {'stage': found['stage'], 'origin': found.get('origin', ''), 'destination': found.get('destination', '')}

def plain(message):
    if isinstance(message, str):
        return message
    if not isinstance(message, list):
        return ''
    return ''.join((str((c.get('data') or {}).get('text', '')) for c in message if isinstance(c, dict) and c.get('type') == 'text'))

class LifeContinuity:

    def __init__(self, db, life):
        self.db = db
        self.life = life
        db.execute('CREATE TABLE IF NOT EXISTS public_life_actions(domain TEXT,receipt TEXT,stage TEXT,origin TEXT,destination TEXT,at REAL,PRIMARY KEY(domain,receipt))')
        db.commit()

    def record_delivery(self, platform, method, params, result, now=None):
        if method != 'send_group_msg' or not isinstance(result, dict) or (not result.get('message_id')) or (result.get('status') == 'failed') or (result.get('retcode', 0) not in (0, None)):
            return
        text = plain(params.get('message'))
        item = action(text)
        if not item:
            return
        session = platform + ':GroupMessage:' + str(params.get('group_id', ''))
        domains = self.db.execute('SELECT DISTINCT domain FROM messages WHERE session=? LIMIT 2', (session,)).fetchall()
        if len(domains) != 1:
            return
        self.db.execute('INSERT OR IGNORE INTO public_life_actions VALUES(?,?,?,?,?,?)', (domains[0][0], str(result['message_id']), item['stage'], item['origin'], item['destination'], time.time() if now is None else now))
        self.db.commit()

    def recent(self, domain, now):
        return [dict(r) for r in self.db.execute('SELECT stage,origin,destination,at FROM public_life_actions WHERE domain=? AND at>=? AND at<=? ORDER BY at DESC LIMIT 5', (domain, now - 21600, now))]

    def hint(self, domain, now=None):
        stamp = campus_now(now).timestamp()
        rows = self.recent(domain, stamp)
        values = [{'stage': r['stage'], 'from': r['origin'], 'to': r['destination'], 'minutes_ago': int((stamp - r['at']) / 60)} for r in rows]
        return RULE + '\n[agent_confirmed_public_actions]\n以下仅是已收到发送回执的当前角色公开角色自述，不包含群来源、人物、私聊内容或原因。没有记录不等于行动已发生。' + EVIDENCE_RULE + '\n' + json.dumps(values, ensure_ascii=False) + '\n[/agent_confirmed_public_actions]'

    def public_hint(self):
        domains = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
        return self.hint(domains[0][0]) if len(domains) == 1 else RULE

    def conflict(self, domain, text, now=None):
        item = action(text)
        if not item:
            return False
        state = self.life.state(domain, now)
        if not state:
            return False
        current = state['current']
        position = int(state['time'][:2]) * 60 + int(state['time'][3:5])
        stage = item['stage']
        if stage == 'travel' and current['kind'] != 'travel':
            return True
        if stage == 'depart':
            previous = state.get('previous') or {}
            just_left = previous.get('location') == item['origin'] and position - previous.get('end', 0) <= 10 and (current['location'] != item['origin'])
            if current['kind'] != 'travel' and (not just_left):
                return True
            if current['kind'] == 'travel' and position - current['start'] > 5:
                return True
        if stage in {'stay', 'arrive'} and item['destination'] != current['location']:
            return True
        stamp = campus_now(now).timestamp()
        rows = self.recent(domain, stamp)
        if rows:
            last = rows[0]
            age = (stamp - last['at']) / 60
            if (stage == 'depart' or (stage == 'travel' and item['origin'])) and last['stage'] in {'depart', 'travel'} and (age > 5):
                return True
            if stage == 'arrive' and last['stage'] in {'stay', 'arrive'} and (last['destination'] == item['destination']) and (age > 10):
                return True
            if stage == 'travel' and last['stage'] == 'travel' and (last['destination'] == item['destination']):
                allowance = max(20, current['end'] - current['start'] + 5) if current['kind'] == 'travel' else 20
                if age > allowance:
                    return True
        return False

    def lacks_completion_evidence(self, domain, text, now=None):
        claims = set(completion_claims(text))
        if not claims:
            return False
        stamp = campus_now(now).timestamp()
        rows = self.db.execute("SELECT text FROM character_journal WHERE domain=? AND active=1\n            AND evidence='owner_verified_screenshot' AND session LIKE '%:GroupMessage:%'\n            AND created BETWEEN ? AND ? ORDER BY created DESC LIMIT 16", (domain, stamp - 21600, stamp)).fetchall()
        confirmed = {claim for row in rows for claim in completion_claims(row[0])}
        return bool(claims - confirmed)

    def planned_reply(self, domain, query, now=None):
        if TRIP_QUESTION.search(query) and TRIP_CHALLENGE.search(query):
            return '我刚才说错了'
        if MEAL_QUESTION.search(query) and (not PAST_MEAL.search(query)):
            state = self.life.state(domain, now)
            if state:
                blocks = [state['current'], *state['remaining_plan_blocks']]
                meal = next((b for b in blocks if b['kind'] == 'meal' and ('晚上' not in query or '晚饭' in b['label'])), None)
                if meal and meal.get('location') == '食堂':
                    return '打算去食堂 菜还没想好'
            return '还没想好吃啥'
        return '这我说不准'

    def guard(self, domain, text, query='', now=None):
        if not text:
            return text
        trip_question = TRIP_QUESTION.search(query) and (not re.match('^\\s*(?:我|本人|咱)(?:刚|已经|还)?(?:在|走|回)', query))
        if trip_question and TRIP_CHALLENGE.search(query):
            stamp = campus_now(now).timestamp()
            last = next((row for row in self.recent(domain, stamp) if row['stage'] == 'travel'), None)
            destination = last['destination'] if last else '宿舍'
            if not destination or self.lacks_completion_evidence(domain, '已经到' + destination + '了', now):
                return '我刚才说错了' if last else '这我说不准'
        if trip_question and TRIP_AT_DESTINATION.search(text):
            if self.lacks_completion_evidence(domain, '已经到宿舍了', now):
                return self.planned_reply(domain, query, now)
        if self.lacks_completion_evidence(domain, text, now):
            return self.planned_reply(domain, query, now)
        if not self.conflict(domain, text, now):
            return text
        if re.search('半.{0,2}小时|不合理|矛盾|不是.{0,8}(?:说|走)|怎么还|学校.{0,5}大', query):
            return '我刚才说错了'
        state = self.life.state(domain, now)
        current = state['current']
        return '在' + current['location'] + '，' + current['label']

    def public_guard(self, umo, text, now=None):
        domains = self.db.execute('SELECT domain FROM character_timetable LIMIT 2').fetchall()
        if len(domains) != 1:
            return text
        guarded = self.life.public_guard(umo, text, now)
        if guarded != text or self.conflict(domains[0][0], text, now) or self.lacks_completion_evidence(domains[0][0], text, now):
            return ''
        return text
