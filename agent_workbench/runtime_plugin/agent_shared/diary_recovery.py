from ..usage_meter import tagged
"""Durable recovery for the diary, within its independent combined daily caps."""
from ..runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import re
import time
import uuid
PROCESS = uuid.uuid4().hex
MAX_ATTEMPTS = 2
MAX_DAILY_CALLS = 3
RETRY_SECONDS = 300
METRICS = re.compile('(?:心情|精力|好奇|压力|自信)\\s*\\d+(?:\\.\\d+)?\\s*[→➝]\\s*\\d+')

async def complete_diary(client, request, ledger=None):
    """Keep usage/finish metadata without changing the ordinary chat helper."""
    body = dict(request)
    thinking = body.pop('thinking')
    reply = None
    try:
        reply = await tagged('growth_diary', client.with_options(max_retries=0, timeout=45).chat.completions.create, **body, extra_body={'thinking': thinking})
    finally:
        if ledger is not None:
            ledger.record('growth_diary', request['model'], reply)
    choice = reply.choices[0]
    usage = getattr(reply, 'usage', None)
    return {'text': choice.message.content or '', 'finish_reason': choice.finish_reason, 'usage': {'input': getattr(usage, 'prompt_tokens', None), 'output': getattr(usage, 'completion_tokens', None)}}
ERRORS = {'non_diary_prose': '情绪数值或来源原文不能直接当作日记正文，已改用有依据的简短补记。', 'invalid_diary_json': '返回内容不是可解析的日记 JSON。', 'invalid_diary_structure': '日记段落结构不正确，应为一到四段。', 'empty_output': '模型没有返回可保存的日记正文。', 'output_truncated': '输出未完整结束，不能直接当作完整日记保存。', 'source_missing': '段落引用的来源不在本次提供的记录中。', 'paragraph_too_long': '单段超过 240 字，或整篇超过 650 字。', 'unsupported_activity': '段落写到了记录无法支持的实际经历。', 'unsupported_quote': '引用片段与所选来源的原文不一致。', 'quote_format': '引用片段应为来源原文中的 2 到 60 个字。', 'unverified_claim': '听说的知识被写成了已核实的结论。', 'emotion_without_source': '段落表达的情绪没有对应的情绪记录。', 'unsupported_emotion_cause': '没有记录支持这段情绪的具体原因，不能把同日发生当成因果。', 'contradictory_mood': '段落的情绪描述与对应时刻的记录不一致。', 'unrelated_reflection': '段落与引用的想法或兴趣没有可核对的关联。', 'unsafe_diary': '段落包含不宜保存的内容。', 'invalid_diary': '日记内容没有通过格式或来源校验。', 'unsupported_diary': '日记段落没有通过内容与来源校验。', 'diary_too_long': '整篇日记超过 650 字。', 'thin_diary': '当天有具体聊天记录，但返回的日记过于简略，或没有结合实际话题。', 'diary_input_cap': '当天剩余输入预算无法容纳安全的短请求。', 'source_changed': '生成期间来源记录发生了改变，本次正文未采用。', 'provider_timeout': '模型请求超时；用量不明时按预留上限记账。', 'provider_connection': '模型连接失败；用量不明时按预留上限记账。', 'provider_error': '模型请求未正常完成；用量不明时按预留上限记账。', 'interrupted': '任务因取消或重启中断，不盲目重放原请求。', 'legacy_validation_error': '旧记录只保存了 ValueError，具体失败的校验项未留存。', 'legacy_failure': '旧记录未保留具体失败原因。'}

def description(code):
    return ERRORS.get(code, ERRORS['legacy_failure'])

def module():
    from . import diary
    return diary

def error_code(exc):
    value = str(exc)
    if value in ERRORS:
        return value
    name = type(exc).__name__
    if 'Timeout' in name:
        return 'provider_timeout'
    if 'Connection' in name:
        return 'provider_connection'
    return 'provider_error'

def legacy_code(value):
    if value in ERRORS:
        return value
    if value == 'ValueError':
        return 'legacy_validation_error'
    if value in {'restart', 'interrupted'}:
        return 'interrupted'
    return 'legacy_failure'

def recovery_view(db, domain, day, at):
    m = module()
    has = m.tables(db)
    entry = db.execute('SELECT state,error FROM growth_diary_entries WHERE domain=? AND day=?', (domain, day)).fetchone() if 'growth_diary_entries' in has else None
    status = db.execute('SELECT * FROM growth_diary_status WHERE domain=? AND day=?', (domain, day)).fetchone() if 'growth_diary_status' in has else None
    info = dict(status) if status else {}
    if not info.get('error_code') and entry and entry['error']:
        info.update(error_code=legacy_code(entry['error']), error_detail=description(legacy_code(entry['error'])))
    attempts = []
    if 'growth_diary_attempts' in has:
        for row in db.execute('SELECT at,state,input_bound,output_bound,used_input,used_output,error_code,error_detail\n            FROM growth_diary_attempts WHERE domain=? AND day=? ORDER BY at,id LIMIT 2', (domain, day)):
            item = dict(row)
            item['time'] = m.datetime.fromtimestamp(item.pop('at'), m.ZONE).strftime('%m-%d %H:%M')
            attempts.append(item)
        r = db.execute('SELECT count(*),coalesce(sum(coalesce(used_input,input_bound)),0),\n            coalesce(sum(coalesce(used_output,output_bound)),0) FROM growth_diary_attempts WHERE run_day=?', (m.day_key(at),)).fetchone()
        info['daily_budget'] = {'input_used_or_reserved': r[1], 'input_limit': m.INPUT_CAP, 'output_used_or_reserved': r[2], 'output_limit': m.OUTPUT_CAP, 'calls': r[0], 'call_limit': MAX_DAILY_CALLS}
    info['attempts'] = attempts
    labels = {'written': '已写好', 'recovered': '已恢复', 'fallback': '已留下简短补记', 'quiet': '今天留白', 'failed': '生成失败，等待恢复', 'interrupted': '任务中断，等待恢复', 'writing': '正在整理'}
    info['label'] = labels.get(entry['state'], '等待整理') if entry else '等待整理'
    budget = info.get('daily_budget', {})
    retry = info.get('retry_after', 0)
    can_retry = bool(entry and entry['state'] == 'fallback' and (len(attempts) < MAX_ATTEMPTS) and (budget.get('calls', MAX_DAILY_CALLS) < MAX_DAILY_CALLS) and (not db.execute('SELECT 1 FROM growth_diary_attempts WHERE domain=? AND day=? AND (used_input IS NULL OR used_output IS NULL)', (domain, day)).fetchone()) and (budget.get('input_limit', 0) - budget.get('input_used_or_reserved', 0) >= 256) and (budget.get('output_limit', 0) - budget.get('output_used_or_reserved', 0) >= 96))
    info['retry_note'] = '空闲后按剩余预算短重试一次，最早配置时区 ' + m.datetime.fromtimestamp(retry, m.ZONE).strftime('%m-%d %H:%M') + '。' if can_retry else '保留简短补记，不再为这篇追加模型调用。' if entry and entry['state'] == 'fallback' else ''
    if can_retry and day < m.day_key(at) and (budget.get('calls', 0) >= 1):
        info['retry_note'] = '今天先给23:59的日记留出预算；这篇明天空闲时再按剩余预算恢复。'
    return info

class DiaryRecovery:

    def setup_recovery(self, usage_path=None):
        self.usage_path = Path(usage_path) if usage_path else None
        self.db.executescript("\n        CREATE TABLE IF NOT EXISTS growth_diary_attempts(\n          id TEXT PRIMARY KEY,run_day TEXT,domain TEXT,day TEXT,at REAL,finished REAL DEFAULT 0,\n          state TEXT,input_bound INTEGER,output_bound INTEGER,used_input INTEGER,used_output INTEGER,\n          error_code TEXT DEFAULT '',error_detail TEXT DEFAULT '',owner TEXT DEFAULT '');\n        CREATE INDEX IF NOT EXISTS diary_attempt_day ON growth_diary_attempts(run_day,domain,day);\n        CREATE TABLE IF NOT EXISTS growth_diary_status(\n          domain TEXT,day TEXT,error_code TEXT DEFAULT '',error_detail TEXT DEFAULT '',\n          mode TEXT DEFAULT '',retry_after REAL DEFAULT 0,resolved INTEGER DEFAULT 0,\n          PRIMARY KEY(domain,day));")
        with self.db:
            for row in self.db.execute('SELECT * FROM growth_diary_jobs ORDER BY at').fetchall():
                if self.db.execute('SELECT 1 FROM growth_diary_attempts WHERE run_day=?', (row['run_day'],)).fetchone():
                    continue
                measured = self.legacy_usage(row)
                state = 'complete' if row['state'] == 'complete' else 'interrupted' if row['state'] in {'reserved', 'interrupted'} else 'failed'
                code = '' if state == 'complete' else legacy_code(row['error'])
                self.db.execute('INSERT OR IGNORE INTO growth_diary_attempts\n                    (id,run_day,domain,day,at,finished,state,input_bound,output_bound,used_input,used_output,error_code,error_detail,owner)\n                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)', ('legacy:' + row['run_day'], row['run_day'], row['domain'], row['day'], row['at'], row['at'], state, row['input_bound'], row['output_bound'], *(measured or (None, None)), code, description(code) if code else '', 'legacy'))
            self.db.execute("UPDATE growth_diary_attempts SET state='interrupted',error_code='interrupted',error_detail=? WHERE state='reserved' AND owner<>?", (description('interrupted'), PROCESS))
            self.db.execute("UPDATE growth_diary_jobs SET state='interrupted',error='restart' WHERE state='reserved'\n                AND NOT EXISTS(SELECT 1 FROM growth_diary_attempts a WHERE a.run_day=growth_diary_jobs.run_day AND a.state='reserved' AND a.owner=?)", (PROCESS,))
            self.db.execute("UPDATE growth_diary_entries SET state='interrupted',error='restart' WHERE state='writing'\n                AND NOT EXISTS(SELECT 1 FROM growth_diary_attempts a WHERE a.domain=growth_diary_entries.domain AND a.day=growth_diary_entries.day AND a.state='reserved' AND a.owner=?)", (PROCESS,))

    def legacy_usage(self, row):
        if self.usage_path is None or not self.usage_path.exists():
            return None
        try:
            with closing(sqlite3.connect(self.usage_path.as_uri() + '?mode=ro', uri=True)) as db:
                rows = db.execute("SELECT uncached_input,cached_input,output,state FROM usage WHERE category='growth_diary' AND at>=? AND at<=?", (row['at'] - 0.5, row['at'] + 60)).fetchall()
            if len(rows) == 1 and rows[0][3] == 'reported' and all((isinstance(v, int) and v >= 0 for v in rows[0][:3])):
                return (rows[0][0] + rows[0][1], rows[0][2])
        except sqlite3.Error:
            pass
        return None

    def allowance(self, at):
        m = module()
        run_day = m.day_key(at)
        r = self.db.execute('SELECT count(*),coalesce(sum(coalesce(used_input,input_bound)),0),\n            coalesce(sum(coalesce(used_output,output_bound)),0) FROM growth_diary_attempts WHERE run_day=?', (run_day,)).fetchone()
        return {'calls': r[0], 'input': max(0, m.INPUT_CAP - r[1]), 'output': max(0, m.OUTPUT_CAP - r[2])}

    def unknown_attempt(self, domain, day):
        return bool(self.db.execute('SELECT 1 FROM growth_diary_attempts WHERE domain=? AND day=? AND (used_input IS NULL OR used_output IS NULL)', (domain, day)).fetchone())

    def attempt_count(self, domain, day):
        return self.db.execute('SELECT count(*) FROM growth_diary_attempts WHERE domain=? AND day=?', (domain, day)).fetchone()[0]

    def status(self, domain, day):
        r = self.db.execute('SELECT * FROM growth_diary_status WHERE domain=? AND day=?', (domain, day)).fetchone()
        return dict(r) if r else {}

    def set_status(self, domain, day, code='', detail='', mode='', retry_after=0, resolved=False):
        self.db.execute('INSERT OR REPLACE INTO growth_diary_status VALUES(?,?,?,?,?,?,?)', (domain, day, code, detail or (description(code) if code else ''), mode, retry_after, int(resolved)))

    def refs(self, sources, ids):
        m = module()
        lookup = {s['id']: s for s in sources}
        return [{'id': key, 'hash': m.source_hash(lookup[key]['text']), 'revision': lookup[key].get('revision')} for key in ids]

    def checked(self, raw, sources, allow_short=False):
        m = module()
        if not str(raw or '').strip():
            raise ValueError('empty_output')
        try:
            data = json.loads(m.re.sub('^```(?:json)?\\s*|\\s*```$', '', str(raw).strip()))
        except (ValueError, TypeError):
            raise ValueError('invalid_diary_json')
        rows = data.get('paragraphs') if isinstance(data, dict) else None
        if not isinstance(rows, list) or not 1 <= len(rows) <= 4:
            raise ValueError('invalid_diary_structure')
        lookup = {s['id']: s for s in sources}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('invalid_diary_structure')
            text = row.get('text')
            if not isinstance(text, str) or not text.strip():
                raise ValueError('empty_output')
            if len(text) > m.PARAGRAPH_CAP:
                raise ValueError('paragraph_too_long')
            if not m.clean(text, m.PARAGRAPH_CAP):
                raise ValueError('unsafe_diary')
            if METRICS.search(text):
                raise ValueError('non_diary_prose')
            if m.unsupported_activity(text):
                raise ValueError('unsupported_activity')
        validated = self.validate(json.dumps(data, ensure_ascii=False), sources)
        for row in rows:
            supports = row.get('sources', [{'source': row.get('source')}])
            if any((row['text'].strip('。.!！?？ \n') == lookup[r['source']]['text'].strip('。.!！?？ \n') for r in supports)):
                raise ValueError('non_diary_prose')
        if not allow_short and (not self.quality_ok(*validated, sources)):
            raise ValueError('thin_diary')
        return validated

    def salvage(self, raw, sources):
        """Keep only independently valid paragraphs; never weaken validation."""
        try:
            text = str(raw).strip()
            start = text.index('{')
            data, _ = json.JSONDecoder().raw_decode(text[start:])
            rows = data.get('paragraphs', []) if isinstance(data, dict) else []
        except (ValueError, TypeError):
            return None
        if not isinstance(rows, list):
            return None
        texts = []
        ids = []
        for row in rows[:4]:
            try:
                body, keys = self.checked(json.dumps({'paragraphs': [row]}, ensure_ascii=False), sources, allow_short=True)
            except (ValueError, TypeError):
                continue
            if len('\n\n'.join(texts + [body])) > module().BODY_CAP:
                continue
            texts.append(body)
            ids.extend(keys)
        return ('\n\n'.join(texts), list(dict.fromkeys(ids))) if texts else None

    def fallback(self, ev):
        """A labeled brief note from the day's evidence, not invented activity."""
        m = module()
        rows = []
        sources = ev['sources']
        for source in sources:
            if source['kind'] != 'emotion':
                continue
            text = source['text']
            mood = m.re.search('心情 (\\d+)→(\\d+)', text)
            if mood:
                after = int(mood[2])
                body = '今天有一阵心情还不错。' if after >= 55 else '今天有一阵有点低落。' if after <= 45 else '今天有一阵心情比较平。'
            elif '好奇' in text:
                body = '今天有一阵好奇心挺足的。'
            elif '精力' in text:
                body = '今天的精神有点变化，先记在这儿。'
            elif '压力' in text:
                body = '今天有一阵压力有点变化。'
            else:
                body = '今天对自己的把握有点变化。'
            rows.append({'text': body, 'source': source['id'], 'quote': text[:min(12, len(text))]})
            break
        for source in sorted(sources, key=lambda s: 0 if s['kind'] == 'interest' else 1):
            if source['kind'] not in {'interest', 'view', 'view_change'}:
                continue
            text = source['text']
            title = source['title']
            if not m.clean(title, 60) or m.re.search('资料|摘录|条目|维基|原文|未覆盖|来源', text):
                continue
            phrase = next((v for v in ('继续了解', '好奇', '想先', '想再', '想多', '想了解', '喜欢', '在意', '愿意') if v in text), None)
            if phrase is None:
                continue
            if phrase == '继续了解':
                body = '今天还想继续了解' + title + '。先慢慢来。'
            elif phrase == '好奇':
                body = '今天对' + title + '还是有点好奇。'
            elif phrase in {'喜欢', '在意'}:
                body = '今天对' + title + '又多了一点' + phrase + '。'
            elif phrase == '愿意':
                body = '今天还愿意多了解一点' + title + '。'
            else:
                body = '今天' + phrase + ('多了解一点' if phrase in {'想先', '想再'} else '了解一点' if phrase == '想多' else '一点') + title + '。'
            rows.append({'text': body, 'source': source['id'], 'quote': phrase})
            break
        valid = self.salvage(json.dumps({'paragraphs': rows}, ensure_ascii=False), sources)
        if valid:
            return valid
        return ('今天没留下足够完整的想法，就先写到这儿。', [])

    def save_body(self, domain, day, body, ids, sources, at, state, code='', detail='', mode='', retry_after=0):
        m = module()
        refs = self.refs(sources, ids)
        if not all((m.reference_valid(self.db, domain, day, r) for r in refs)):
            raise ValueError('source_changed')
        with self.db:
            self.db.execute('INSERT INTO growth_diary_entries(domain,day,state,body,source_ids,written,error)\n                VALUES(?,?,?,?,?,?,?) ON CONFLICT(domain,day) DO UPDATE SET state=excluded.state,body=excluded.body,\n                source_ids=excluded.source_ids,written=excluded.written,error=excluded.error', (domain, day, state, body, json.dumps(refs), at, code))
            self.set_status(domain, day, code, detail, mode, retry_after, state in {'written', 'recovered', 'quiet'})

    def repair_local(self, domain, day, at):
        entry = self.db.execute('SELECT * FROM growth_diary_entries WHERE domain=? AND day=?', (domain, day)).fetchone()
        if not entry or entry['state'] not in {'failed', 'interrupted'}:
            return False
        code = legacy_code(entry['error'])
        ev = module().evidence(self.db, domain, day)
        body, ids = self.fallback(ev)
        self.save_body(domain, day, body, ids, ev['sources'], at, 'fallback', code, mode='local_fallback', retry_after=at + RETRY_SECONDS)
        return True

    def repair_existing_prose(self, domain, day, at):
        entry = self.db.execute('SELECT body,state FROM growth_diary_entries WHERE domain=? AND day=?', (domain, day)).fetchone()
        if not entry or entry['state'] not in {'written', 'recovered', 'fallback'}:
            return False
        ev = module().evidence(self.db, domain, day)
        copied = any((entry['body'].strip('。.!！?？ \n') == s['text'].strip('。.!！?？ \n') for s in ev['sources']))
        technical = bool(re.search('今天记下了「(?:资料|条目|维基|原文)', entry['body']))
        if not METRICS.search(entry['body']) and (not copied) and (not technical):
            return False
        body, ids = self.fallback(ev)
        self.save_body(domain, day, body, ids, ev['sources'], at, 'fallback', 'non_diary_prose', mode='local_fallback', retry_after=at + RETRY_SECONDS)
        return True

    def retry_wire(self, day, ev, voice, model, budget):
        m = module()
        rule = m.RULE + ' 本次为短恢复或错过定时后的补写，目标120到220字、最多三段；有具体聊天就围绕具体话题写，不套模板。'
        chats = [s for s in ev['sources'] if s['kind'] == 'conversation']
        thoughts = [s for s in ev['sources'] if s['kind'] not in {'emotion', 'conversation'}]
        feelings = [s for s in ev['sources'] if s['kind'] == 'emotion']
        selected = chats[:1] + thoughts[:1] + feelings[:1]
        if not selected:
            raise ValueError('diary_input_cap')
        voice = voice[:300]
        for _ in range(12):
            payload = {'date': day, 'voice': voice, 'sources': [{k: s[k] for k in ('id', 'kind', 'title', 'text')} for s in selected]}
            for source in payload['sources']:
                source['text'] = source['text'][:380]
            req = {'model': model, 'messages': [{'role': 'system', 'content': rule}, {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}], 'max_tokens': min(m.RETRY_OUTPUT_CAP, budget['output']), 'stream': False, 'thinking': {'type': 'disabled'}}
            bound = sum((self.tokenizer.count(x['content']) + 12 for x in req['messages'])) + 128
            if bound <= min(m.RETRY_INPUT_CAP, budget['input']) and req['max_tokens'] >= 96:
                return (req, selected, bound)
            if voice:
                voice = ''
            elif len(selected) > 1:
                selected.pop()
            else:
                break
        raise ValueError('diary_input_cap')

    def choose_day(self, domain, yesterday, at):
        first = self.db.execute("SELECT value FROM growth_diary_meta WHERE key='start_day'").fetchone()[0]
        days = [yesterday] + [r[0] for r in self.db.execute("SELECT day FROM growth_diary_entries WHERE domain=? AND day>=? AND day<? AND state IN ('failed','interrupted','fallback') ORDER BY day DESC LIMIT 7", (domain, first, yesterday))]
        for day in days:
            entry = self.db.execute('SELECT state FROM growth_diary_entries WHERE domain=? AND day=?', (domain, day)).fetchone()
            if entry and entry['state'] in {'written', 'recovered', 'quiet', 'writing'}:
                continue
            if entry and entry['state'] in {'failed', 'interrupted'}:
                return day
            if entry and entry['state'] == 'fallback':
                if self.attempt_count(domain, day) >= MAX_ATTEMPTS or self.unknown_attempt(domain, day) or self.status(domain, day).get('retry_after', 0) > at:
                    continue
                budget = self.allowance(at)
                if budget['calls'] >= MAX_DAILY_CALLS or budget['input'] < 256 or budget['output'] < 96:
                    continue
            if day < module().day_key(at) and self.allowance(at)['calls'] >= 1:
                continue
            return day
        return None

    async def recovery_tick(self, domain, complete, common='', model=model_name(), now=None):
        import asyncio
        m = module()
        at = self.clock() if now is None else now
        yesterday = self.due(at)
        if self.closed or not domain or (not yesterday) or self.lock.locked():
            return False
        async with self.lock:
            day = self.choose_day(domain, yesterday, at)
            if not day:
                return False
            if self.repair_local(domain, day, at):
                return True
            ev = m.evidence(self.db, domain, day)
            if not any((len(s['text']) >= 2 for s in ev['sources'])):
                self.save_body(domain, day, '这天没留下新的想法，就先留白吧。', [], [], at, 'quiet')
                return True
            prior = self.attempt_count(domain, day)
            budget = self.allowance(at)
            if prior and self.unknown_attempt(domain, day) or prior >= MAX_ATTEMPTS or budget['calls'] >= MAX_DAILY_CALLS or (budget['input'] < 256) or (budget['output'] < 96):
                return False
            voice = self.voice(domain, common)
            try:
                if prior or day < m.day_key(at):
                    request, sources, bound = self.retry_wire(day, ev, voice, model, budget)
                else:
                    request, sources = self.wire(day, ev, voice, model)
                    bound = sum((self.tokenizer.count(x['content']) + 12 for x in request['messages'])) + 128
                    if bound > budget['input'] or request['max_tokens'] > budget['output']:
                        request, sources, bound = self.retry_wire(day, ev, voice, model, budget)
            except ValueError:
                try:
                    request, sources, bound = self.retry_wire(day, ev, voice, model, budget)
                except ValueError:
                    body, ids = self.fallback(ev)
                    self.save_body(domain, day, body, ids, ev['sources'], at, 'fallback', 'diary_input_cap', mode='local_fallback', retry_after=at + RETRY_SECONDS)
                    return True
            ident = uuid.uuid4().hex
            run_day = m.day_key(at)
            try:
                self.db.execute('BEGIN IMMEDIATE')
                current = self.allowance(at)
                if self.attempt_count(domain, day) >= MAX_ATTEMPTS or (prior and self.unknown_attempt(domain, day)) or (day < run_day and current['calls'] >= 1) or (current['calls'] >= MAX_DAILY_CALLS) or (bound > current['input']) or (request['max_tokens'] > current['output']):
                    self.db.rollback()
                    return False
                if self.db.execute("SELECT 1 FROM growth_diary_attempts WHERE domain=? AND day=? AND state='reserved'", (domain, day)).fetchone():
                    self.db.rollback()
                    return False
                self.db.execute("INSERT INTO growth_diary_attempts(id,run_day,domain,day,at,state,input_bound,output_bound,owner)\n                    VALUES(?,?,?,?,?,'reserved',?,?,?)", (ident, run_day, domain, day, at, bound, request['max_tokens'], PROCESS))
                self.db.execute("INSERT OR IGNORE INTO growth_diary_jobs(run_day,domain,day,at,state,input_bound,output_bound) VALUES(?,?,?,?,'reserved',?,?)", (run_day, domain, day, at, m.INPUT_CAP, m.OUTPUT_CAP))
                self.db.execute("INSERT OR IGNORE INTO growth_diary_entries(domain,day,state) VALUES(?,?,'writing')", (domain, day))
                self.db.commit()
            except Exception:
                self.db.rollback()
                raise
            code = ''
            detail = ''
            raw = ''
            known = None
            try:
                result = await asyncio.wait_for(complete(request), 50)
                if self.closed:
                    raise asyncio.CancelledError()
                raw = result.get('text', '') if isinstance(result, dict) else result
                if isinstance(result, dict):
                    usage = result.get('usage') or {}
                    a = usage.get('input')
                    b = usage.get('output')
                    if all((isinstance(v, int) and (not isinstance(v, bool)) and (v >= 0) for v in (a, b))) and a + b > 0:
                        known = (a, b)
                    if result.get('finish_reason') != 'stop':
                        raise ValueError('output_truncated')
                body, ids = self.checked(raw, sources)
                previous = self.status(domain, day)
                self.save_body(domain, day, body, ids, ev['sources'], at, 'recovered' if prior else 'written', previous.get('error_code', ''), previous.get('error_detail', ''), mode='retry' if prior else 'model')
            except (Exception, asyncio.CancelledError) as exc:
                code = 'interrupted' if isinstance(exc, asyncio.CancelledError) else error_code(exc)
                detail = description(code)
                salvaged = self.salvage(raw, sources) if raw and code != 'source_changed' else None
                fresh = m.evidence(self.db, domain, day)
                try:
                    if salvaged:
                        good = self.quality_ok(*salvaged, sources)
                        self.save_body(domain, day, *salvaged, ev['sources'], at, 'recovered' if good else 'fallback', code, detail, 'local_repair' if good else 'partial_draft', 0 if good else at + RETRY_SECONDS)
                    else:
                        body, ids = self.fallback(fresh)
                        self.save_body(domain, day, body, ids, fresh['sources'], at, 'fallback', code, detail, 'local_fallback', at + RETRY_SECONDS)
                except ValueError:
                    self.save_body(domain, day, '今天先写到这里。', [], [], at, 'fallback', 'source_changed', mode='local_fallback', retry_after=at + RETRY_SECONDS)
                if isinstance(exc, asyncio.CancelledError):
                    raise
            finally:
                with self.db:
                    self.db.execute('UPDATE growth_diary_attempts SET state=?,finished=?,used_input=?,used_output=?,error_code=?,error_detail=? WHERE id=?', ('failed' if code else 'complete', self.clock(), *(known or (None, None)), code, detail, ident))
                    self.db.execute('UPDATE growth_diary_jobs SET state=?,error=? WHERE run_day=? AND domain=? AND day=?', ('failed' if code else 'complete', code, run_day, domain, day))
            return True
