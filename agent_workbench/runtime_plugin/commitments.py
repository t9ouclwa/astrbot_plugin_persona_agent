"""Source-linked future self-decisions, with local calendar projection and no LLM calls."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from datetime import date, datetime, timedelta
import hashlib
import json
import re
import time
try:
    from .agent_shared.state import campus_now, write_day
    from .agent_shared.safety import unsafe_memory, SECRET
except ImportError:
    from agent_shared.state import campus_now, write_day
    from agent_shared.safety import unsafe_memory, SECRET
MARKER = '[agent_commitments]'
ACTIONS = ()
UNCERTAIN = re.compile('如果|假如|比如|例如|我要是|要是真|也许|或许|可能|说不定|不一定|有空|有机会|想去|想回|再考虑|还没定|待定|再说|以为|本来想|之前想|差点|开玩笑|[？?「“"]')
FOREIGN = re.compile('^\\s*(?:他|她|你|别人|同学|室友|群友)|(?:他说|她说|转述|复述|引用|假装|扮演|就说|说一句|照着)')
CHANGE = re.compile('改到|改成|推迟到|提前到|取消|别回|不回|不去|不看|不玩')
NEGATIVE = re.compile('不(?:再)?(?:回家|回去|去机厅|打游戏|看电影|去书店|散步|复习|读书|玩游戏)|别(?:回|去)|取消')

def digest(*values):
    return hashlib.sha256('\x00'.join(map(str, values)).encode()).hexdigest()[:24]

def action(text):
    for item in setting('schedule.activity_templates', []):
        if re.search(item['pattern'], text):
            return (item['id'], item['label'])
    for key, label, pattern in ACTIONS:
        if re.search(pattern, text):
            return (key, label)
    generic = re.search('(?:整理|练习|阅读|学习|参加|参观|运动|跑步|画画|写作业)[\\u3400-\\u9fffA-Za-z0-9]{0,16}', text)
    if generic:
        label = re.sub('(?:一下|一会|一趟|啊|呀|呢|吧|啦)+$', '', generic[0])
        if not re.search('不|别|取消', text[max(0, generic.start() - 2):generic.start()]):
            return ('activity:' + digest(label), label)
    return None

def resolve_day(text, stamp):
    """Resolve relative dates using the original source clock, never replay time."""
    stamp = campus_now(stamp)
    found = re.search('(20\\d{2})[-年](\\d{1,2})[-月](\\d{1,2})(?:[日号])?', text)
    if found:
        try:
            return date(*map(int, found.groups()))
        except ValueError:
            return None
    found = re.search('(?:(\\d{1,2})月)?(\\d{1,2})[号日]', text)
    if found:
        month = int(found[1] or stamp.month)
        try:
            value = date(stamp.year, month, int(found[2]))
            if not found[1] and value < stamp.date():
                year, month = (stamp.year + 1, 1) if month == 12 else (stamp.year, month + 1)
                value = date(year, month, int(found[2]))
            return value
        except ValueError:
            return None
    for word, days in [('大后天', 3), ('后天', 2), ('明天', 1), ('明早', 1), ('明晚', 1), ('今天', 0), ('今晚', 0)]:
        if word in text:
            return stamp.date() + timedelta(days=days)
    found = re.search('(下下|下|这|本)?(?:周|星期|礼拜)([一二三四五六日天])', text)
    if found:
        target = '一二三四五六日'.index(found[2].replace('天', '日'))
        week = stamp.date() - timedelta(days=stamp.weekday())
        result = week + timedelta(days=target + (14 if found[1] == '下下' else 7 if found[1] == '下' else 0))
        if not found[1] and result < stamp.date():
            result += timedelta(days=7)
        return result
    return None

def explicit_minute(text):
    match = re.search('(凌晨|早上|上午|中午|下午|晚上|今晚)?\\s*([零一二两三四五六七八九十\\d]{1,3})(?::([0-5]\\d)|点(半|\\d{1,2}分?)?)', text)
    if not match:
        return None
    try:
        from .timetable import hour_word
    except ImportError:
        from timetable import hour_word
    try:
        hour = hour_word(match[2])
    except ValueError:
        return None
    minute = int(match[3] or ('30' if match[4] == '半' else (match[4] or '0').rstrip('分')))
    if match[1] in {'下午', '晚上', '今晚'} and hour < 12:
        hour += 12
    return hour * 60 + minute if hour < 24 and minute < 60 else None

def candidate(text, query, at):
    if not isinstance(text, str) or not 2 <= len(text) <= 500 or unsafe_memory(text) or SECRET.search(text):
        return None
    if UNCERTAIN.search(text) or FOREIGN.search(text) or NEGATIVE.search(text) or re.search('假设|假装|复述|照着|说一句|如果|假如|比如', query):
        return None
    if re.search('(?:想|希望|考虑).{0,12}(?:去|回|看|玩|读|写|练|整理|复习)', text) and (not re.search('决定|定了|已经想好|想好了|准备|打算', text)):
        return None
    selected = action(text)
    if not selected:
        return None
    if not re.search('我|准备|打算|决定|就去|就回|那就', text):
        if not (re.search('你|当前角色|当前角色', query) and re.match('^(?:好|行|去|回|会|嗯)', text)):
            return None
    stamp = campus_now(datetime.fromtimestamp(at, campus_now().tzinfo))
    own_day, query_day = (resolve_day(text, stamp), resolve_day(query, stamp))
    if own_day and query_day and (own_day != query_day):
        return None
    due = own_day or query_day
    if due is None or not 0 <= (due - stamp.date()).days <= 90:
        return None
    return {'key': selected[0], 'label': selected[1], 'date': due.isoformat(), 'minute': explicit_minute(text)}

def split_replace(blocks, boundaries, choose, merge_key=lambda item: None):
    result = []
    previous_key = None
    for block in blocks:
        points = sorted({block['start'], block['end'], *(p for p in boundaries if block['start'] < p < block['end'])})
        for a, b in zip(points, points[1:]):
            item = choose({**block, 'start': a, 'end': b})
            key = merge_key(item)
            if result and key is not None and (key == previous_key) and (result[-1]['end'] == a) and ({k: v for k, v in result[-1].items() if k not in {'start', 'end'}} == {k: v for k, v in item.items() if k not in {'start', 'end'}}):
                result[-1]['end'] = b
            else:
                result.append(item)
            previous_key = key
    return result

class Commitments:

    def __init__(self, life):
        self.life = life
        self.db = life.db
        self.db.executescript('\n        CREATE TABLE IF NOT EXISTS character_commitments(\n          id TEXT PRIMARY KEY,domain TEXT,action_key TEXT,label TEXT,due_date TEXT,\n          start_minute INTEGER,exact_time INTEGER,duration INTEGER,return_date TEXT,return_minute INTEGER,\n          state TEXT,visibility TEXT,source_session TEXT,source_group TEXT,source_receipt TEXT,\n          source_text TEXT,source_at REAL,memory_id INTEGER,created REAL,updated REAL,note TEXT,\n          UNIQUE(domain,action_key,due_date));\n        CREATE TABLE IF NOT EXISTS character_commitment_sources(\n          domain TEXT,session TEXT,receipt TEXT,commitment_id TEXT,text TEXT,at REAL,\n          PRIMARY KEY(domain,session,receipt));\n        CREATE TABLE IF NOT EXISTS character_commitment_events(\n          id INTEGER PRIMARY KEY,commitment_id TEXT,from_state TEXT,to_state TEXT,\n          receipt TEXT,reason TEXT,at REAL);\n        CREATE TABLE IF NOT EXISTS character_commitment_projections(\n          commitment_id TEXT,date TEXT,before_blocks TEXT,after_blocks TEXT,at REAL,\n          PRIMARY KEY(commitment_id,date));\n        ')
        self.db.commit()
        self.has_memories = bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='memories'").fetchone())

    def rows(self, domain, *, active=True):
        sql = 'SELECT * FROM character_commitments WHERE domain=?'
        if active:
            sql += " AND state IN ('recorded','scheduled','needs_time')"
            if self.has_memories:
                sql += ' AND (memory_id IS NULL OR EXISTS(SELECT 1 FROM memories m WHERE m.id=memory_id AND m.active=1))'
        return [dict(r) for r in self.db.execute(sql + ' ORDER BY due_date,created', (domain,))]

    def transition(self, item, state, receipt, reason, now):
        self.db.execute('INSERT INTO character_commitment_events(commitment_id,from_state,to_state,receipt,reason,at) VALUES(?,?,?,?,?,?)', (item['id'], item['state'], state, receipt, reason, now.timestamp()))
        self.db.execute('UPDATE character_commitments SET state=?,updated=?,note=? WHERE id=?', (state, now.timestamp(), reason, item['id']))

    def observe(self, domain, session, receipt, text, group='', *, query='', source_at=None, now=None, _owner_change=False):
        now = campus_now(now)
        at = now.timestamp() if source_at is None else source_at
        if not receipt or self.db.execute('SELECT 1 FROM character_commitment_sources WHERE domain=? AND session=? AND receipt=?', (domain, session, str(receipt))).fetchone():
            return None
        if not _owner_change:
            proof = self.db.execute('SELECT text,at FROM reply_deliveries WHERE domain=? AND session=? AND receipt=?', (domain, session, str(receipt))).fetchone()
            if not proof or proof[0] != text:
                return None
            at = proof[1]
        item = candidate(text, query, at)
        if not item:
            return None
        if date.fromisoformat(item['date']) < now.date():
            return None
        ident = digest(domain, item['key'], item['date'])
        old = self.db.execute('SELECT * FROM character_commitments WHERE id=?', (ident,)).fetchone()
        if old and old['state'] not in {'recorded', 'scheduled', 'needs_time'}:
            return None
        if not old:
            self.db.execute('INSERT INTO character_commitments VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)', (ident, domain, item['key'], item['label'], item['date'], item['minute'], int(item['minute'] is not None), 120 if item['key'] in {'home', 'movie'} else 60, None, None, 'recorded', 'public' if group else 'private', session, str(group), str(receipt), text, at, None, now.timestamp(), now.timestamp(), ''))
            source = self.db.execute("SELECT id FROM messages WHERE domain=? AND session=? AND message_id IN (?,?) AND role='assistant' ORDER BY id DESC LIMIT 1", (domain, session, str(receipt), 'sent:' + str(receipt))).fetchone()
            content = f"已约定{item['date']}{item['label']}；这是待执行计划，尚不代表已经完成"
            cur = self.db.execute('INSERT INTO memories(domain,subject_type,subject_id,field,kind,content,visibility,source_session,\n              source_group,source_sender,source_message,confidence,created,updated,active,hits) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,0)', (domain, 'bot', 'self', 'commitment:' + ident, 'plan', content, 'public' if group else 'private', session, str(group), domain.rsplit(':', 1)[-1], source[0] if source else None, 1.0, at, now.timestamp()))
            self.db.execute('UPDATE character_commitments SET memory_id=? WHERE id=?', (cur.lastrowid, ident))
            self.db.execute('INSERT INTO character_commitment_events(commitment_id,from_state,to_state,receipt,reason,at) VALUES(?,?,?,?,?,?)', (ident, '', 'recorded', str(receipt), 'confirmed_self_decision', now.timestamp()))
        self.db.execute('INSERT INTO character_commitment_sources VALUES(?,?,?,?,?,?)', (domain, session, str(receipt), ident, text, at))
        self.db.commit()
        self.schedule(ident, now)
        return ident

    def base(self, domain, day):
        stamp = datetime.combine(day, datetime.min.time(), tzinfo=campus_now().tzinfo)
        self.life.outings.ensure(domain, stamp)
        row = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, day.isoformat())).fetchone()
        return (row[0], json.loads(row[1]))

    def schedule(self, ident, now=None):
        now = campus_now(now)
        row = self.db.execute('SELECT * FROM character_commitments WHERE id=?', (ident,)).fetchone()
        if not row or row['state'] not in {'recorded', 'needs_time'}:
            return
        item = dict(row)
        due = date.fromisoformat(item['due_date'])
        _, blocks = self.base(item['domain'], due)
        cutoff = now.hour * 60 + now.minute if due == now.date() else 0
        preference = max(13 * 60 if item['action_key'] == 'home' else 9 * 60, (cutoff + 14) // 15 * 15)
        outside = item['action_key'] in {'arcade', 'movie', 'bookshop', 'stroll'}
        travel = 20 if outside else 0
        duration = item['duration'] + 2 * travel
        hard = [b for b in blocks if b['kind'] in {'course', 'sleep', 'meal', 'routine'} or (b.get('commitment_id') and b['commitment_id'] != ident) or (b['kind'] == 'travel' and re.search('教室|下课', b['label']))]
        starts = [item['start_minute']] if item['exact_time'] else sorted({preference, *(b['end'] for b in hard if b['end'] >= preference)})
        start = next((a for a in starts if a is not None and a >= cutoff and (a + duration <= 1440) and (not any((b['start'] < a + duration and a < b['end'] for b in hard)))), None)
        if start is None:
            self.transition(item, 'needs_time', item['source_receipt'], '没有不冲突的时段，保留约定待协调', now)
            self.db.commit()
            return
        return_day = None
        return_minute = None
        if item['action_key'] == 'home':
            week = self.life.timetable.week(item['domain']) or {}
            next_course = next((due + timedelta(days=n) for n in range(1, 9) if week.get(str((due + timedelta(days=n)).weekday()))), None)
            if next_course:
                return_day = next_course - timedelta(days=1)
                return_minute = 20 * 60
                if return_day == due and return_minute - 120 < start + 120:
                    self.transition(item, 'needs_time', item['source_receipt'], '回家与下一节课之间没有合理往返时间，待协调', now)
                    self.db.commit()
                    return
        self.db.execute('UPDATE character_commitments SET start_minute=?,return_date=?,return_minute=? WHERE id=?', (start, return_day.isoformat() if return_day else None, return_minute, ident))
        self.db.commit()
        item.update(start_minute=start, return_date=return_day.isoformat() if return_day else None, return_minute=return_minute)
        end_day = return_day or due
        try:
            for n in range((end_day - due).days + 1):
                self.project_item(item, due + timedelta(days=n), now)
        except ValueError:
            self.restore(item, now)
            self.transition(item, 'needs_time', item['source_receipt'], '行程或课程已变化，保留约定待重新协调', now)
            self.db.commit()
            return
        self.transition(item, 'scheduled', item['source_receipt'], '已排入行程；未指定时刻和返校段为可调整的排程默认值', now)
        self.db.commit()

    def project_item(self, item, day, now):
        if day < now.date():
            return
        domain = item['domain']
        ident = item['id']
        due = date.fromisoformat(item['due_date'])
        revision, blocks = self.base(domain, day)
        cutoff = now.hour * 60 + now.minute if day == now.date() else 0
        start = item['start_minute']
        end = start + item['duration']
        home = item['action_key'] == 'home'
        return_day = date.fromisoformat(item['return_date']) if item['return_date'] else None
        a = start if day == due else 0
        z = item['return_minute'] if home and day == return_day else 1440 if home else end + (40 if item['action_key'] in {'arcade', 'movie', 'bookshop', 'stroll'} else 0)
        if any((b['kind'] == 'course' and b['start'] < z and (max(a, cutoff) < b['end']) for b in blocks)):
            raise ValueError('约定与新的固定课程冲突，需要重新协调')
        if any((b.get('commitment_id') == ident for b in blocks)):
            return
        borders = {a, z}
        if a < cutoff < z:
            borders.add(cutoff)
        if home:
            if day == due:
                borders.add(end)
            if day == return_day:
                borders.add(z - 120)
        else:
            travel = 20 if item['action_key'] in {'arcade', 'movie', 'bookshop', 'stroll'} else 0
            borders.update({start + travel, z - travel})

        def choose(b):
            t = b['start']
            if t < max(a, cutoff) or t >= z:
                return b
            if home:
                if day == due and t < end:
                    kind, label, place = ('travel', '回家，路上', '校外')
                elif day == return_day and t >= z - 120:
                    kind, label, place = ('travel', '返校，路上', '校外')
                else:
                    kind, place = (b['kind'], '家')
                    label = b['label'] if kind in {'sleep', 'routine'} else '在家吃饭' if kind == 'meal' else '在家休息'
                    if kind == 'travel':
                        kind = 'free'
            else:
                outside = item['action_key'] in {'arcade', 'movie', 'bookshop', 'stroll'}
                if outside and (t < start + 20 or t >= z - 20):
                    kind, label, place = ('travel', '去校外，路上' if t < start + 20 else '回学校，路上', '校园')
                else:
                    kind, label = ('free', item['label'])
                    place = next((r.get('location','') for r in setting('schedule.activity_templates',[]) if r['id']==item['action_key']),b['location'])
            return {**b, 'kind': kind, 'label': label, 'location': place, 'commitment_id': ident}
        projected = split_replace(blocks, borders, choose, lambda b: b.get('commitment_id'))
        if projected == blocks:
            return
        raw = self.db.execute('SELECT blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, day.isoformat())).fetchone()
        if not raw or json.loads(raw[0]) != blocks:
            raise ValueError('行程刚被更新')
        before = raw[0]
        after = json.dumps(projected, ensure_ascii=False)
        self.db.execute('BEGIN IMMEDIATE')
        try:
            write_day(self.db, domain, day.isoformat(), revision, before, projected, now.isoformat())
            self.db.execute('INSERT OR REPLACE INTO character_commitment_projections VALUES(?,?,?,?,?)', (ident, day.isoformat(), before, after, now.timestamp()))
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

    def project(self, domain, stamp, blocks):
        day = stamp.date()
        disabled = self.db.execute("SELECT c.* FROM character_commitments c JOIN memories m ON c.memory_id=m.id WHERE c.domain=? AND c.state IN ('recorded','scheduled','needs_time') AND m.active=0", (domain,)).fetchall() if self.has_memories else []
        for row in disabled:
            item = dict(row)
            self.restore(item, stamp)
            self.transition(item, 'disabled', '', '原计划记忆已被手动停用，不重新学习或恢复', stamp)
        if disabled:
            self.db.commit()
        for item in self.rows(domain):
            due = date.fromisoformat(item['due_date'])
            if item['state'] == 'scheduled' and due <= day <= date.fromisoformat(item['return_date'] or item['due_date']):
                try:
                    self.project_item(item, day, stamp)
                except ValueError:
                    self.restore(item, stamp)
                    self.transition(item, 'needs_time', '', '课表或行程发生变化，保留约定待重新协调', stamp)
                    self.db.commit()
        row = self.db.execute('SELECT blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, day.isoformat())).fetchone()
        return json.loads(row[0]) if row else blocks

    def restore(self, item, now):
        """Remove only unchanged tagged intervals; retain past time and later manual edits."""
        for saved in self.db.execute('SELECT * FROM character_commitment_projections WHERE commitment_id=? ORDER BY date', (item['id'],)).fetchall():
            day = date.fromisoformat(saved['date'])
            if day < now.date():
                continue
            current = self.db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (item['domain'], saved['date'])).fetchone()
            if not current:
                continue
            blocks = json.loads(current['blocks'])
            before = json.loads(saved['before_blocks'])
            after = json.loads(saved['after_blocks'])
            cutoff = now.hour * 60 + now.minute if day == now.date() else 0

            def pick(rows, t):
                return next((b for b in rows if b['start'] <= t < b['end']))

            def choose(b):
                if b['start'] < cutoff or b.get('commitment_id') != item['id'] or b['kind'] == 'course':
                    return b
                expected = pick(after, b['start'])
                clean = {k: v for k, v in b.items() if k != 'commitment_id'}
                if any((b[k] != expected.get(k) for k in ('kind', 'label', 'location'))):
                    return clean
                prior = pick(before, b['start'])
                return {**prior, 'start': b['start'], 'end': b['end']}
            borders = {cutoff, *(b['start'] for b in before), *(b['end'] for b in before), *(b['start'] for b in after), *(b['end'] for b in after)}

            def merge_key(b):
                prior = pick(before, b['start'])
                attrs = lambda x: {k: v for k, v in x.items() if k not in {'start', 'end'}}
                return (prior['start'], prior['end']) if attrs(b) == attrs(prior) else None
            updated = split_replace(blocks, borders, choose, merge_key)
            if updated != blocks:
                with self.db:
                    write_day(self.db, item['domain'], saved['date'], current['revision'], current['blocks'], updated, now.isoformat())

    def change(self, ident, *, receipt, reason, new_date=None, now=None):
        now = campus_now(now)
        row = self.db.execute('SELECT * FROM character_commitments WHERE id=?', (ident,)).fetchone()
        if not row or row['state'] not in {'recorded', 'scheduled', 'needs_time'}:
            return None
        item = dict(row)
        target = date.fromisoformat(new_date) if new_date else None
        if target and (not 0 <= (target - now.date()).days <= 90):
            raise ValueError('新日期不在可安排范围')
        if target and target.isoformat() == item['due_date']:
            return ident
        self.restore(item, now)
        self.transition(item, 'rescheduled' if target else 'cancelled', receipt, reason, now)
        if item['memory_id']:
            self.db.execute('UPDATE memories SET active=0 WHERE id=?', (item['memory_id'],))
        self.db.commit()
        if target:
            return self.observe(item['domain'], item['source_session'], receipt, '我决定' + target.isoformat() + item['label'], item['source_group'], source_at=now.timestamp(), now=now, _owner_change=True)
        return ident

    def owner_command(self, event, owner, now=None):
        if str(event.get_sender_id()) != str(owner):
            return None
        text = str(event.message_str or '')
        if re.search('[？?「“"]|回不回|去不去|要不要|会不会|是不是|有没有|取消了没|改好了没|(?:吗|么|不)[啊呀呢吧。!]*$|(?:我|他|她)(?:想|要|打算|准备)|如果|假如', text) or not re.search('你|当前角色|当前角色', text):
            return None
        selected = action(text)
        directive = re.search('改到|改成|推迟到|提前到|取消|(?:你|当前角色|当前角色).{0,8}(?:别|不要|不用)', text)
        if not selected or not directive:
            return None
        domain = f'qq:{event.get_self_id()}'
        receipt = 'owner:' + str(event.message_obj.message_id)
        previous = self.db.execute('SELECT e.commitment_id FROM character_commitment_events e JOIN character_commitments c ON c.id=e.commitment_id WHERE c.domain=? AND e.receipt=? LIMIT 1', (domain, receipt)).fetchone()
        if previous:
            return previous[0]
        choices = [r for r in self.rows(domain) if r['action_key'] == selected[0]]
        if len(choices) != 1:
            return None
        stamp = campus_now(now)
        match = re.search('(?:改到|改成|推迟到|提前到)(.+)', text)
        target = resolve_day(match[1], stamp) if match else None
        if match and (not target):
            return None
        return self.change(choices[0]['id'], receipt=receipt, reason='主人本轮明确改期或取消', new_date=target.isoformat() if target else None, now=stamp)

    def hint(self, domain, session='', *, owner_private=False, now=None):
        stamp = campus_now(now)
        items = [r for r in self.rows(domain) if (r['visibility'] == 'public' or r['source_session'] == session or owner_private) and date.fromisoformat(r['return_date'] or r['due_date']) >= stamp.date() and ((date.fromisoformat(r['due_date']) - stamp.date()).days <= 14)]
        if not items:
            return ''
        data = [{'date': r['due_date'], 'activity': r['label'], 'state': r['state'], 'start': r['start_minute'], 'return_date': r['return_date']} for r in items[:3]]
        return MARKER + '\n已经说定并保存的自己的计划。先按这份约定和课表回答，不因换群或隔天就否认；改期或取消要有明确决定并留痕。scheduled才是已排入行程，未排定不说已安排。计划不等于已完成；默认返校段可调整，不编造已经到达或实际执行的结果。只自然回答本次相关一句，不逐条复述。\n' + json.dumps(data, ensure_ascii=False) + '\n[/agent_commitments]'

    def guard(self, domain, text, query='', now=None):
        stamp = campus_now(now)
        if not re.search('回家|回不回|回去|今天回', query):
            return text
        active = [r for r in self.rows(domain) if r['action_key'] == 'home' and r['due_date'] == stamp.date().isoformat() and (r['state'] == 'scheduled')]
        if active and re.search('不回|没(?:有)?(?:说|约|定)|忘了|不记得', text) and (not re.search('改期|取消|改到|推迟', text)):
            return '回，今天已经留了时间'
        return text
