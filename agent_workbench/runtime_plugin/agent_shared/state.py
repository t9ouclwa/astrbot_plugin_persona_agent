"""Pure clock/affect/plan rules and transaction-local schedule writers."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from datetime import datetime
from zoneinfo import ZoneInfo
import json, math, re
CAMPUS = calendar_zone()
SELF_BASE = setting('emotion.baseline')

def campus_now(now=None):
    if now is None:
        return datetime.now(calendar_zone())
    if now.tzinfo is None:
        raise ValueError('An explicit clock must be timezone aware')
    return now.astimezone(calendar_zone())

def recover(value, base, elapsed, duration):
    return base + (value - base) * max(0.0, 1.0 - (max(0.0, elapsed) / duration) ** 2)

def affect_values(anchor, updated, now):
    result = {}
    for key, base in SELF_BASE.items():
        item = anchor.get(key, base)
        value = item.get('value', base) if isinstance(item, dict) else item
        at = item.get('at', updated) if isinstance(item, dict) else updated
        try:
            value = float(value)
            at = float(at)
        except (TypeError, ValueError):
            value = base
            at = now
        if not math.isfinite(value) or not math.isfinite(at):
            value = base
            at = now
        result[key] = max(-1 if key == 'mood' else 0, min(1, recover(value, base, now - at, setting('emotion.recovery_seconds')[key])))
    return result

def minute(value):
    if not isinstance(value, str) or not re.fullmatch('(?:[01]\\d|2[0-3]):[0-5]\\d', value):
        raise ValueError('时间格式应为 HH:MM')
    a, b = map(int, value.split(':'))
    return a * 60 + b

def clean_text(value, limit=300):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError('内容不能为空或过长')
    if re.search('sk-[A-Za-z0-9]{12,}|(?:api.?key|密码|密钥)\\s*[:：=]\\s*\\S+', value, re.I):
        raise ValueError('不要在记忆里保存密码或密钥')
    return value.strip()

def week(value):
    if not isinstance(value, dict) or set(value) != {str(x) for x in range(7)}:
        raise ValueError('课表必须包含完整七天')
    result = {}
    for day, entries in value.items():
        if not isinstance(entries, list) or len(entries) > 6:
            raise ValueError('每天最多6节安排')
        rows = []
        for row in entries:
            if not isinstance(row, dict) or set(row) != {'name', 'start', 'end'}:
                raise ValueError('课程字段不正确')
            name = clean_text(row['name'], 30)
            a, b = (minute(row['start']), minute(row['end']))
            if a >= b:
                raise ValueError('课程结束必须晚于开始')
            rows.append({'name': name, 'start': row['start'], 'end': row['end']})
        rows.sort(key=lambda x: x['start'])
        if any((a['end'] > b['start'] for a, b in zip(rows, rows[1:]))):
            raise ValueError('课程时间不能重叠')
        result[day] = rows
    return result

def day_changes(before, blocks, cutoff, *, mode='console'):
    if not isinstance(blocks, list) or len(blocks) != len(before):
        raise ValueError('不增删或移动时间段；课程时间请改周课表')
    result = []
    for original, changed in zip(before, blocks):
        if not isinstance(changed, dict) or set(changed) != set(original):
            raise ValueError('日程字段不正确')
        if any((changed[k] != original[k] for k in ('start', 'end'))):
            raise ValueError('不移动生活时间段；课程时间请改周课表')
        if changed == original:
            result.append(dict(original))
            continue
        if original['kind'] == 'course' or original['end'] <= cutoff:
            raise ValueError('已经过去的安排和固定课程不能改写')
        if mode == 'chat' and original['kind'] != 'free':
            raise ValueError('只能修改自由活动，课程和固定作息保留')
        if changed['kind'] not in {'free', 'sleep', 'routine', 'travel', 'meal'}:
            raise ValueError('活动类型不正确')
        item = {**changed, 'label': clean_text(changed['label'], 60), 'location': clean_text(changed['location'], 40)}
        if original['start'] < cutoff:
            result.extend([{**original, 'end': cutoff}, {**item, 'start': cutoff}])
        else:
            result.append(item)
    return result

def write_day(db, domain, date, revision, old_blocks, blocks, stamp):
    """Caller owns BEGIN/COMMIT and authentication; both entrances use this writer."""
    current = db.execute('SELECT revision FROM character_timetable WHERE domain=?', (domain,)).fetchone()
    row = db.execute('SELECT revision,blocks FROM character_day_plans WHERE domain=? AND date=?', (domain, date)).fetchone()
    if not current or not row or current[0] != revision or (row[0] != revision) or (row[1] != old_blocks):
        raise ValueError('日程或课表已变化，请刷新后重试')
    db.execute('INSERT INTO character_day_plan_history VALUES(?,?,?,?,?)', (domain, date, revision, old_blocks, stamp))
    db.execute('UPDATE character_day_plans SET blocks=? WHERE domain=? AND date=?', (json.dumps(blocks, ensure_ascii=False), domain, date))

def write_week(db, domain, days, source, stamp):
    days = week(days)
    db.execute('INSERT INTO character_timetable VALUES(?,?,1,?,?) ON CONFLICT(domain) DO UPDATE SET days=excluded.days,\n        revision=character_timetable.revision+1,source=excluded.source,updated=excluded.updated', (domain, json.dumps(days, ensure_ascii=False), source, stamp))

def plan_view(blocks, now):
    stamp = campus_now(now)
    position = stamp.hour * 60 + stamp.minute
    return [{**b, 'active': b['start'] <= position < b['end'], 'time': f"{b['start'] // 60:02d}:{b['start'] % 60:02d} — {b['end'] // 60:02d}:{b['end'] % 60:02d}"} for b in blocks]
