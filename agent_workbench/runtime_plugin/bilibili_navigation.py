"""Own public browsing context and one durable, model-chosen related-video step."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
import re
try:
    from .bilibili_recall import clean
    from .video_context import shrink
except ImportError:
    from bilibili_recall import clean
    from video_context import shrink
MAX_DEPTH = 3
MAX_AGE = 7200
BVID = re.compile('BV[A-Za-z0-9]{10}\\Z')
RULE = '结合browsing_context里的真实最近浏览记录，自己判断是否还想沿这个方向看。可以发现自己接连在看某主题，也可以没发现、没兴趣或换方向，不强求保持爱好。可附browse对象：next为related_candidates里真实存在且想看的bvid，回首页则为空；why为20字内具体理由，topic为当前标题/简介/字幕中逐字出现的2到20字主题，noticed为25字内这次注意到的兴趣变化，没有就留空。curious为是否仍有具体好奇的布尔值。相关候选只有标题，尚未观看，不把候选写成看过的经历；只有来源明确为related时才能说沿相关推荐追看。不喜欢且无好奇、没有真正想看的候选时next留空；可以随时返回首页。'

def setup(db):
    db.execute('CREATE TABLE IF NOT EXISTS bilibili_navigation(\n      bvid TEXT PRIMARY KEY,created REAL NOT NULL,source TEXT NOT NULL,\n      root_bvid TEXT NOT NULL,parent_bvid TEXT NOT NULL,depth INTEGER NOT NULL,\n      action TEXT NOT NULL,reason TEXT NOT NULL,topic TEXT NOT NULL,notice TEXT NOT NULL,\n      next_video TEXT NOT NULL,state TEXT NOT NULL,stop_reason TEXT NOT NULL\n    )')

def take(db, now):
    db.execute("UPDATE bilibili_navigation SET state='expired' WHERE state='queued' AND created<?", (now - MAX_AGE,))
    for record in db.execute("SELECT * FROM bilibili_navigation WHERE state='queued' ORDER BY created DESC").fetchall():
        row = dict(record)
        try:
            video = json.loads(row['next_video'])
        except (ValueError, TypeError):
            video = {}
        bvid = video.get('bvid', '')
        if row['depth'] >= MAX_DEPTH or not BVID.fullmatch(str(bvid)) or db.execute('SELECT 1 FROM bilibili_experiences WHERE bvid=?', (bvid,)).fetchone():
            db.execute("UPDATE bilibili_navigation SET state='cancelled' WHERE bvid=?", (row['bvid'],))
            continue
        db.execute("UPDATE bilibili_navigation SET state='consumed' WHERE bvid=?", (row['bvid'],))
        parent = db.execute('SELECT title FROM bilibili_experiences WHERE bvid=?', (row['bvid'],)).fetchone()
        return {'video': video, 'root_bvid': row['root_bvid'], 'parent_bvid': row['bvid'], 'parent_title': clean(parent[0], 80) if parent else '', 'depth': row['depth'] + 1}
    return None

def context(db, source, seed, candidates):
    recent = []
    for row in db.execute("SELECT bvid,title,source,evidence,reflection FROM bilibili_experiences WHERE state='reviewed' ORDER BY created DESC LIMIT 3"):
        evidence = json.loads(row['evidence'])
        recent.append({'title': clean(row['title'], 60), 'reaction': clean(row['reflection'], 60), 'liked': evidence.get('liked'), 'source': row['source']})
    seen = {r[0] for r in db.execute('SELECT bvid FROM bilibili_experiences')}
    shortlist = []
    ids = set()
    for v in candidates:
        if not isinstance(v, dict):
            continue
        bvid = v.get('bvid', '')
        title = clean(v.get('title'), 80)
        if not BVID.fullmatch(str(bvid)) or not title or bvid in seen or (bvid in ids):
            continue
        ids.add(bvid)
        shortlist.append({'bvid': bvid, 'title': title, 'creator': clean(v.get('creator'), 50), 'category': clean(v.get('category'), 30)})
        if len(shortlist) >= 5:
            break
    return {'source': source, 'depth': seed['depth'], 'parent_title': seed.get('parent_title', ''), 'recent_own_videos': recent, 'related_candidates': shortlist if seed['depth'] < MAX_DEPTH else []}

def pack(instruction, title, evidence, browse, count, limit):
    bundle = json.loads(json.dumps({'title': title, **evidence, 'browsing_context': browse}, ensure_ascii=False))
    if 'decoding' in bundle:
        bundle['decoding'] = [{k: p[k] for k in ('label', 'status', 'hash_verified', 'gzip_verified') if k in p} for p in bundle['decoding']]
    if bundle.get('subtitle_context_windows'):
        bundle['subtitles'] = []
    while True:
        text = json.dumps(bundle, ensure_ascii=False)
        if count(instruction) + count(text) + 256 <= limit:
            return (text, bundle['browsing_context'])
        if len(bundle.get('subtitles', [])) > 1:
            bundle['subtitles'] = bundle['subtitles'][:max(1, len(bundle['subtitles']) // 2)]
        elif len(bundle.get('description', '')) > 80:
            bundle['description'] = bundle['description'][:max(80, len(bundle['description']) // 2)]
        elif len(bundle['browsing_context']['recent_own_videos']) > 1:
            bundle['browsing_context']['recent_own_videos'].pop()
        elif len(bundle['browsing_context']['related_candidates']) > 2:
            bundle['browsing_context']['related_candidates'].pop()
        elif bundle.get('subtitles') and len(bundle['subtitles'][0].get('text', '')) > 60:
            bundle['subtitles'][0]['text'] = bundle['subtitles'][0]['text'][:60]
        elif bundle.get('decoded_excerpts'):
            section = bundle['decoded_excerpts'][-1]
            if len(section.get('text', '')) > 120:
                section['text'] = section['text'][:max(120, len(section['text']) // 2)]
            else:
                bundle['decoded_excerpts'].pop()
        elif bundle.get('subtitle_context_windows') and shrink(bundle['subtitle_context_windows']):
            pass
        else:
            return (None, None)

def save(db, bvid, title, source, evidence, item, browse, seed, now, source_text=''):
    raw = item.get('browse', {})
    raw = raw if isinstance(raw, dict) else {}
    material = title + ' ' + evidence.get('description', '') + ' ' + source_text + ' ' + ' '.join((str(s.get('text', '')) for s in evidence.get('subtitles', [])))
    topic = clean(raw.get('topic'), 20)
    if not 2 <= len(topic) <= 20 or topic not in material:
        topic = ''
    why = clean(raw.get('why'), 40)
    notice = clean(raw.get('noticed'), 50)
    repeated = sum((topic in r['title'] or topic in r['reaction'] for r in browse['recent_own_videos'])) if topic else 0
    if not topic or topic not in notice or (not repeated):
        notice = ''
    requested = raw.get('next', '')
    candidate = next((v for v in browse['related_candidates'] if v['bvid'] == requested), None)
    interested = item.get('liked') is True or item.get('curious') is True
    stop = ''
    action = 'home'
    if requested:
        if seed['depth'] >= MAX_DEPTH:
            stop = 'depth_limit'
        elif not interested:
            stop = 'no_interest'
        elif not candidate or not why:
            stop = 'invalid_choice'
        else:
            action = 'related'
    db.execute("UPDATE bilibili_navigation SET state='cancelled' WHERE state='queued'")
    db.execute('INSERT OR REPLACE INTO bilibili_navigation VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)', (bvid, now, source, seed['root_bvid'] or bvid, seed['parent_bvid'], seed['depth'], action, why, topic, notice, json.dumps(candidate if action == 'related' else {}, ensure_ascii=False), 'queued' if action == 'related' else 'home', stop))
    return {'next_action': action, 'reason': why, 'topic': topic, 'noticed': notice, 'next_bvid': candidate['bvid'] if action == 'related' else '', 'stop_reason': stop}
