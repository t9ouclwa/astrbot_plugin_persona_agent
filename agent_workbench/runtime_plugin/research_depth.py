"""Bilibili-shared research reservations and source-linked public reading."""
from .runtime_config import usage_cost, model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio
from datetime import datetime
import json
import math
from pathlib import Path
import re
import sqlite3
import time
from contextlib import closing
from zoneinfo import ZoneInfo
ZONE = calendar_zone()

class BudgetExhausted(ValueError):
    pass

class ResearchBudget:

    def __init__(self, db, shared_path=None):
        self.db = db
        if shared_path is None:
            filename = db.execute('PRAGMA database_list').fetchone()[2]
            if not filename:
                raise ValueError('shared_bilibili_budget_path_required')
            shared_path = Path(filename).parent / 'bilibili.sqlite3'
        self.shared_path = Path(shared_path)
        db.executescript("CREATE TABLE IF NOT EXISTS research_costs(\n            id INTEGER PRIMARY KEY, day TEXT NOT NULL, run_id INTEGER NOT NULL,\n            reserved INTEGER NOT NULL, cost INTEGER NOT NULL, state TEXT NOT NULL, at REAL NOT NULL\n        );\n        CREATE TABLE IF NOT EXISTS research_steps(\n            run_id INTEGER, step INTEGER, query TEXT, sources TEXT, reflection TEXT DEFAULT '',\n            unresolved TEXT DEFAULT '', PRIMARY KEY(run_id,step)\n        );\n        CREATE TABLE IF NOT EXISTS exploration_bilibili_sources(\n            bvid TEXT, topic TEXT, url TEXT, title TEXT, excerpt TEXT, question TEXT,\n            created REAL, active INTEGER NOT NULL DEFAULT 1, PRIMARY KEY(bvid,topic)\n        );")
        if 'shared_ticket' not in {r[1] for r in db.execute('PRAGMA table_info(research_costs)')}:
            db.execute('ALTER TABLE research_costs ADD COLUMN shared_ticket INTEGER')
        columns = {r[1] for r in db.execute('PRAGMA table_info(research_steps)')}
        if 'destination' not in columns:
            db.execute("ALTER TABLE research_steps ADD COLUMN destination TEXT DEFAULT '{}'")
        if 'state' not in columns:
            db.execute("ALTER TABLE research_steps ADD COLUMN state TEXT DEFAULT 'read'")
        if 'excerpt_kind' not in {r[1] for r in db.execute('PRAGMA table_info(exploration_bilibili_sources)')}:
            db.execute("ALTER TABLE exploration_bilibili_sources ADD COLUMN excerpt_kind TEXT DEFAULT 'subtitle'")
        db.commit()

    def reserve(self, run, input_tokens, output_tokens, at=None, *, explicit=False):
        at = time.time() if at is None else at
        day = datetime.fromtimestamp(at, calendar_zone()).date().isoformat()
        amount = math.ceil(price_tokens(input_tokens, output_tokens))
        shared_ticket = None
        if self.shared_path:
            from .bilibili_task import connect
            from .bilibili_sessions import spent, budget
            with closing(connect(self.shared_path)) as shared:
                shared.execute('BEGIN IMMEDIATE')
                try:
                    enabled = shared.execute('SELECT enabled OR scheduled_enabled FROM bilibili_settings').fetchone()[0]
                    if not (enabled or explicit) or spent(shared, at) + amount > budget(shared):
                        raise BudgetExhausted('bilibili_shared_budget_or_pause')
                    shared_ticket = shared.execute("INSERT INTO bilibili_research_costs(run_id,reserved,cost,state,at) VALUES(?,?,?,'reserved',?)", (run, amount, amount, at)).lastrowid
                    shared.commit()
                except BaseException:
                    shared.rollback()
                    raise
        self.db.execute('BEGIN IMMEDIATE')
        try:
            ident = self.db.execute("INSERT INTO research_costs(day,run_id,reserved,cost,state,at)\n                                    VALUES(?,?,?,?,'reserved',?)", (day, run, amount, amount, at)).lastrowid
            if shared_ticket:
                self.db.execute('UPDATE research_costs SET shared_ticket=? WHERE id=?', (shared_ticket, ident))
            self.db.commit()
            return ident
        except BaseException:
            self.db.rollback()
            raise

    def settle(self, ident, usage):
        prompt = getattr(usage, 'prompt_tokens', None)
        output = getattr(usage, 'completion_tokens', None)
        if type(prompt) is not int or type(output) is not int or prompt < 0 or (output < 0) or (prompt + output == 0):
            return
        cost = usage_cost(usage,price_tokens(prompt,output))
        if self.shared_path:
            from .bilibili_task import connect
            row = self.db.execute('SELECT shared_ticket FROM research_costs WHERE id=?', (ident,)).fetchone()
            if row and row[0]:
                with closing(connect(self.shared_path)) as shared, shared:
                    shared.execute("UPDATE bilibili_research_costs SET cost=?,state='reported' WHERE id=?", (cost, row[0]))
        with self.db:
            self.db.execute("UPDATE research_costs SET cost=?,state='reported' WHERE id=?", (cost, ident))

    def status(self, at=None):
        if self.shared_path:
            from .bilibili_task import connect
            from .bilibili_sessions import spent, budget
            with closing(connect(self.shared_path)) as shared:
                from .bilibili_sessions import usage
                accounting = usage(shared, at)
                used = accounting['used']
                limit = accounting['budget']
                if accounting['period'] == 'daily':
                    research, unknown = shared.execute("SELECT coalesce(sum(cost),0),coalesce(sum(state='reserved'),0) FROM bilibili_research_costs WHERE at>=? AND at<?", (accounting['start'], accounting['end'])).fetchone()
                else:
                    research, unknown = shared.execute("SELECT coalesce(sum(cost),0),coalesce(sum(state='reserved'),0) FROM bilibili_research_costs").fetchone()
                enabled = bool(shared.execute('SELECT enabled OR scheduled_enabled FROM bilibili_settings').fetchone()[0])
            return {'shared': True, 'budget': limit, 'used': used, 'research_used': research, 'unknown': unknown, 'enabled': enabled, 'period': accounting['period'], 'day': accounting['day'], 'timezone': accounting['timezone'], 'lifetime_used': accounting['lifetime_used']}

def import_bilibili(exploration, path):
    """Import only public, positively reviewed source topics; no credential access."""
    try:
        from .exploration import safe_topic, safe_text
    except ImportError:
        from exploration import safe_topic, safe_text
    if not Path(path).is_file() or not exploration.development:
        return 0
    db = exploration.db
    domain = exploration.development.domain()
    if not domain:
        return 0
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as source:
        source.row_factory = sqlite3.Row
        rows = source.execute("SELECT bvid,title,evidence,reflection,created FROM bilibili_experiences WHERE state='reviewed' ORDER BY created DESC LIMIT 200").fetchall()
    added = 0
    for row in rows:
        evidence = json.loads(row['evidence'])
        if not (evidence.get('liked') is True or evidence.get('particularly_liked') is True):
            continue
        material = row['title'] + ' ' + evidence.get('description', '') + ' ' + ' '.join((str(x.get('text', '')) for x in evidence.get('subtitles', [])))
        topics = evidence.get('ips') or evidence.get('keywords') or []
        if not isinstance(topics, list):
            continue
        for value in topics[:2]:
            topic = safe_topic(value)
            if not topic or topic not in material or (not safe_text(topic, 45)):
                continue
            excerpt = ' '.join((str(x.get('text', '')) for x in evidence.get('subtitles', [])))[:1800]
            excerpt_kind = 'subtitle'
            if not excerpt:
                excerpt = str(evidence.get('description', ''))[:1800] or row['title'][:1800]
                excerpt_kind = 'description' if evidence.get('description') else 'title'
            if not safe_text(excerpt, 1800) or not excerpt:
                continue
            question = topic + '有哪些值得进一步了解的具体特点？'
            with db:
                result = db.execute('INSERT OR IGNORE INTO exploration_bilibili_sources\n                    (bvid,topic,url,title,excerpt,question,created,excerpt_kind) VALUES(?,?,?,?,?,?,?,?)', (row['bvid'], topic, 'https://www.bilibili.com/video/' + row['bvid'], row['title'], excerpt, question, row['created'], excerpt_kind))
            if not result.rowcount:
                continue
            exploration.notice(topic)
            if not exploration.development.ensure_question(domain, topic):
                continue
            with db:
                db.execute("INSERT OR IGNORE INTO development_observations\n                  (domain,topic,origin,source_key,growth_id,positive,url,at)\n                  VALUES(?,?,'bilibili',?,0,1,?,?)", (domain, topic, row['bvid'], 'https://www.bilibili.com/video/' + row['bvid'], row['created']))
            added += 1
    return added

async def read_in_depth(exploration, run, item, question, complete, search, fetch):
    try:
        from .exploration import safe_text, source_url, normalized, unsafe_memory, SECRET
    except ImportError:
        from exploration import safe_text, source_url, normalized, unsafe_memory, SECRET
    e = exploration
    prior = [dict(r) for r in e.db.execute('SELECT content,url FROM exploration_knowledge WHERE topic=? AND active=1 ORDER BY checked DESC LIMIT 6', (item['topic'],))]
    prior = [r for r in prior if source_url(r['url'])]
    video = [dict(r) for r in e.db.execute('SELECT url,title,excerpt,excerpt_kind FROM exploration_bilibili_sources WHERE topic=? AND active=1 ORDER BY created DESC LIMIT 2', (item['topic'],))]
    plan = await e.model(run, 'plan', {'topic': item['topic'], 'question': question or {}, 'known_facts': prior, 'video_excerpts': video, 'own_followup': item.get('followup_query')}, complete)
    from .research_routes import search_plan, allowed_source
    requests = search_plan(plan, item['topic'])
    sources = []
    seen = set()
    images = []
    total_saved = 0
    result = {}
    bundle = {}
    for step in range(3):
        if e.initiative and (not e.initiative.allowed(run)):
            raise ValueError('goal_withdrawn')
        query, options = requests[min(step, len(requests) - 1)]
        e.update(run, stage='search', query=query)
        with e.db:
            e.db.execute('UPDATE exploration_runs SET searches=searches+1 WHERE id=?', (run,))
            e.db.execute("INSERT OR REPLACE INTO research_steps(run_id,step,query,sources,destination,state) VALUES(?,?,?,'[]',?,'searching')", (run, step + 1, query, json.dumps({'engine': 'AnySearch', 'zone': 'cn', 'language': 'zh-CN', **options}, ensure_ascii=False)))
        rows = await asyncio.wait_for(search(query, **options), 25)
        pages = 0
        from urllib.parse import urlsplit
        used_hosts = {urlsplit(source['url']).hostname for source in sources}
        rows = sorted((row for row in rows[:8] if isinstance(row, dict)), key=lambda row: urlsplit(source_url(row.get('url', ''))).hostname in used_hosts)
        for row in rows:
            if not isinstance(row, dict):
                continue
            url = source_url(row.get('url', ''))
            title = str(row.get('title', ''))[:120]
            if not url or not allowed_source(url) or url in seen or (not safe_text(title, 120)):
                continue
            seen.add(url)
            if pages >= 2:
                break
            pages += 1
            with e.db:
                e.db.execute('UPDATE exploration_runs SET fetches=fetches+1 WHERE id=?', (run,))
            try:
                page = await asyncio.wait_for(fetch(url), 14)
            except Exception:
                continue
            final = source_url(page.get('fetched_url', ''))
            raw = str(page.get('content', ''))[:12000]
            if not final or not allowed_source(final) or (not raw) or unsafe_memory(raw) or SECRET.search(raw):
                continue
            if page.get('title') and safe_text(page['title'], 120):
                title = page['title']
            sources.append({'url': final, 'title': title, 'content': raw, 'level': 'page_excerpt'})
            for image in page.get('images', [])[:2]:
                if isinstance(image, dict) and len(images) < 4:
                    images.append({'id': len(images), 'url': image.get('url', ''), 'page_url': final, 'caption': str(image.get('caption') or title)[:60]})
        if not sources:
            with e.db:
                e.db.execute("UPDATE research_steps SET state='no_body',unresolved='本步没有取得可读正文' WHERE run_id=? AND step=?", (run, step + 1))
            continue
        request = e.wire('learn', {'topic': item['topic'], 'sources': sources, 'image_candidates': images, 'previous_uncertainty': result.get('unresolved', ''), **({'question': {k: question[k] for k in ('id', 'question', 'angle')}} if question else {})})
        bundle = json.loads(request['messages'][1]['content'])
        result = await e.model(run, 'learn', bundle, complete)
        if e.initiative and (not e.initiative.allowed(run)):
            raise ValueError('goal_withdrawn')
        saved = e.save(run, item['topic'], result.get('facts', []), bundle['sources'], time.time())
        total_saved += saved
        unresolved = result.get('unresolved', '')
        if not safe_text(unresolved, 180):
            unresolved = ''
        reflection = result.get('reflection', '')
        if not safe_text(reflection, 80):
            reflection = ''
        with e.db:
            e.db.execute("UPDATE research_steps SET sources=?,reflection=?,unresolved=?,state='read' WHERE run_id=? AND step=?", (json.dumps(bundle['sources'], ensure_ascii=False), reflection, unresolved, run, step + 1))
        followup = result.get('next_query')
        if step < 2 and safe_text(followup, 140) and (normalized(item['topic']) in normalized(followup)):
            request = search_plan({'searches': [{'query': followup, 'where': result.get('next_where', 'web'), 'language': result.get('next_language', 'zh-CN'), 'site': result.get('next_site', '')}]}, item['topic'])[0]
            if len(requests) <= step + 1:
                requests.append(request)
            else:
                requests[step + 1] = request
        if result.get('interested') is False:
            break
        answers = result.get('answers', [])
        if not isinstance(answers, list):
            answers = []
        answered = any((isinstance(a, dict) and question and (a.get('question_id') == question['id']) and (type(a.get('source')) is int) and (0 <= a['source'] < len(bundle['sources'])) and isinstance(a.get('quote'), str) and (len(a['quote']) >= 12) and (a['quote'] in bundle['sources'][a['source']]['content']) and any((f.get('quote') == a['quote'] and f.get('source') == a['source'] for f in result.get('facts', []) if isinstance(f, dict))) for a in answers if isinstance(answers, list)))
        if answered and (not unresolved):
            break
    return (total_saved, result, bundle)
