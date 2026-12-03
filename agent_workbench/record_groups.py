"""Read-only console grouping; original memories, receipts and ledgers stay intact."""
import re
import unicodedata


def topic_label(value):
    text = unicodedata.normalize('NFKC', str(value or '')).strip()
    text = re.sub(r'\s*[-–—|｜]\s*(?:维基百科|維基百科|Wikipedia)(?:[，,].*)?$', '', text, flags=re.I)
    text = re.sub(r'\s*Steam\s*官方(?:故事)?简介(?:\([^)]*\))?$', '', text, flags=re.I)
    return text.strip(' 《》「」')


def topic_key(value):
    return re.sub(r'[\W_]+', '', topic_label(value)).casefold()


def record_order(value):
    text=str(value or '')
    return (0,int(text)) if text.isdecimal() else (1,text)


class TopicIndex:
    """Only exact spelling/source-title variants merge. Never merge by substring.

    A series, sequel, artist and song remain distinct objects.
    """
    def __init__(self, topics=(), metadata=()):
        self.labels = {}
        for topic in topics:
            label = topic_label(topic)
            if label:self.labels.setdefault(topic_key(label), label)
        self.metadata={self.key(row['topic']):row for row in metadata}

    def key(self, topic):return topic_key(topic)
    def label(self, topic):return self.labels.get(self.key(topic), topic_label(topic))
    def category(self, topic):return category_for(self.label(topic),self.metadata.get(self.key(topic)))


def category_for(topic, evidence=None):
    evidence = evidence or {}
    # Known topic names classify first; recorded video categories fill gaps.
    category = str(evidence.get('category') or evidence.get('content_kind') or '')
    rules = [('游戏',r'游戏|电子竞技|手游|单机|game|gaming|esports'),
             ('音乐',r'音乐|歌曲|翻唱|演奏|唱片|music|song|concert'),
             ('影视与动画',r'影视|电影|动画|动漫|番剧|cinema|movie|anime'),
             ('科技与 AI',r'科技|数码|计算机|人工智能|(?<![a-z])AI(?![a-z])|模型|显卡|编程|机器人|technology|software'),
             ('知识与文化',r'知识|历史|文化|文学|考古|科普|科学|science|history'),
             ('生活与其他',r'生活|美食|动物|料理|日常|旅行|旅游|food|travel|lifestyle')]
    for value in (str(topic), category):
        for label, pattern in rules:
            if re.search(pattern, value, re.I):return label
    return '其他主题'


def latest_interest(index, observations):
    latest = {}
    for row in observations:
        if row.get('origin') not in {'bilibili','exploration'}:continue
        key = index.key(row.get('topic'))
        order = (row.get('at') or 0, row.get('id') or 0)
        if key and (key not in latest or order > latest[key][0]):
            latest[key] = (order, bool(row.get('positive')))
    return {key:positive for key, (_,positive) in latest.items()}


def group_topics(rows, index, stamp='updated'):
    groups = {}
    for row in rows:
        key = index.key(row.get('topic'))
        if not key:continue
        group = groups.setdefault(key, {'key':key,'topic':index.label(row['topic']),
                                       'category':index.category(row['topic']),
                                       'aliases':[], 'records':[], 'updated':0})
        if row['topic'] not in group['aliases']:group['aliases'].append(row['topic'])
        group['records'].append(row)
        group['updated'] = max(group['updated'], row.get(stamp) or 0)
    for group in groups.values():
        group['records'].sort(key=lambda row:(row.get(stamp) or 0, record_order(row.get('id'))))
        group['count'] = len(group['records'])
        group['first_record_id'] = group['records'][0].get('id')
    return sorted(groups.values(), key=lambda g:(-g['updated'],g['topic']))


def growth_view(items, development, images, index, observations):
    interest = latest_interest(index, observations)
    visible, archived = [], []
    for row in items:
        if row.get('kind') not in {'interest','view'}:continue
        key = index.key(row.get('topic'))
        hidden = not row.get('active') or (interest.get(key) is False and not row.get('reviewed'))
        (archived if hidden else visible).append(row)
    groups = group_topics(visible,index)
    by_key = {g['key']:g for g in groups}
    for field in ('interests','views','questions','disputed'):
        for row in development.get(field,[]):
            key = index.key(row.get('topic'))
            if not key or interest.get(key) is False:continue
            if field=='interests' and row.get('stage')=='paused':continue
            if field!='interests' and key not in by_key:continue
            if key not in by_key:
                by_key[key] = {'key':key,'topic':index.label(row['topic']),'category':index.category(row['topic']),
                               'aliases':[row['topic']],'records':[],'count':0,'updated':row.get('updated',0)}
                groups.append(by_key[key])
            by_key[key].setdefault(field,[]).append(row)
    groups.sort(key=lambda g:(-g['updated'],g['topic']))
    saved = [{**row,'topic':row.get('topic') or '未标主题的图片'} for row in images if row.get('active') and row.get('status')=='saved']
    image_groups = group_topics(saved,index,stamp='created')
    return {'topics':groups,'images':image_groups,'archived_count':len(archived),
            'archived_topics':group_topics(archived,index),'visible_records':len(visible),
            'saved_images':len(saved),'hidden_images':len(images)-len(saved)}


def video_view(records):
    interested, other, archived = [], [], []
    for row in records:
        evidence = row.get('evidence') or {}
        if evidence.get('liked') is False:
            archived.append({'bvid':row['bvid'],'title':row['title'],'cost':row.get('cost',0),'created':row.get('created',0)})
        else:
            target = interested if evidence.get('liked') is True or evidence.get('particularly_liked') is True else other
            target.append(row)
    categories = {}
    for row in interested:
        label = category_for(row['title'],row.get('evidence'))
        categories.setdefault(label,[]).append(row)
    return {'categories':[{'category':label,'bvids':[row['bvid'] for row in rows],'count':len(rows)} for label,rows in categories.items()],
            'interested_count':len(interested),'other_bvids':[row['bvid'] for row in other],'archived':archived,
            'archived_count':len(archived),'total':len(records)}
