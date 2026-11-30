"""Process-local, versioned configuration for one isolated agent deployment."""
from copy import deepcopy
import math
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from ..config import defaults, validate

_current=defaults()

def configure(value):
    global _current
    _current=validate(value)
    import sys
    state=sys.modules.get(__package__+'.agent_shared.state')
    if state:
        state.SELF_BASE.clear();state.SELF_BASE.update(_current['emotion']['baseline'])
    for name,module in list(sys.modules.items()):
        if name.startswith(__package__+'.') and module:
            zone=budget_zone() if name.endswith(('.exploration','.research_depth')) else calendar_zone()
            for attr in ('ZONE','MEMORY_ZONE','CAMPUS'):
                if isinstance(getattr(module,attr,None),ZoneInfo):setattr(module,attr,zone)

def setting(path, fallback=None):
    value=_current
    try:
        for part in path.split('.'):value=value[part]
    except (KeyError,TypeError):return fallback
    return deepcopy(value)

def model_name():return setting('model.name') or 'unconfigured-model'
def model_host():return urlsplit(setting('model.base_url','')).hostname
def calendar_zone():return ZoneInfo(setting('schedule.timezone','UTC'))
def budget_zone():return ZoneInfo(setting('budget.timezone','UTC'))
def enabled(feature):return bool(setting('runtime.enabled',False) and setting('features.'+feature,False))
def live():return setting('runtime.mode')=='live'

def price_tokens(input_tokens,output_tokens,cached_tokens=0):
    cached=max(0,min(input_tokens,cached_tokens))
    return math.ceil((input_tokens-cached)*setting('model.input_per_million',0)+cached*setting('model.cached_input_per_million',0)+output_tokens*setting('model.output_per_million',0))

def reservation_cost():
    return price_tokens(3600+4*setting('model.image_tokens_per_image',4096),400)

def provider_ready(provider):
    if not live() and provider and getattr(getattr(provider,'client',None),'_agent_simulated',False):return True
    if not live() or not provider or provider.get_model()!=model_name():return False
    client=getattr(provider,'client',None)
    configured=setting('model.base_url','').rstrip('/')
    actual=str(getattr(client,'base_url','')).rstrip('/')
    return bool(client and hasattr(client,'chat') and hasattr(client.chat,'completions') and configured and configured==actual and (not setting('budget.cost_limit_enabled',True) or setting('model.pricing_confirmed',False)))

def persona_text(scope='all'):
    role=setting('role');parts=[]
    for key,label in [('name','名称'),('pronouns','称呼与人称'),('background','背景'),('personality','性格与边界'),('speaking_style','表达习惯')]:
        if key=='background' and not role['background_enabled']:continue
        if role[key]:parts.append(label+'：'+role[key])
    if role['keywords']:parts.append('性格关键词：'+'、'.join(role['keywords']))
    if role['catchphrases']:
        parts.append('口癖只在合适的情感和语境中自然使用，不强行出现、不每句重复。情感标签描述表达方式，不证明真实经历或已经产生了某种情绪。')
        for row in role['catchphrases']:
            parts.append('口癖：'+row['text']+('；表达的感情：'+row['emotion'] if row['emotion'] else '')+('；适合的场景：'+row['context'] if row['context'] else ''))
    parts.extend(str(k)+'：'+str(v) for k,v in role['attributes'].items() if v)
    rules=[r for r in setting('rules',[]) if r['enabled'] and r['scope'] in {'all',scope}]
    parts.extend(r['instruction'] for r in sorted(rules,key=lambda r:-r['priority']))
    return '\n'.join(parts)

def build_day_blocks(entries):
    """Only configured anchors/routines; all other time remains unassigned."""
    def minute(text):return int(text[:2])*60+int(text[3:])
    blocks=[];location=setting('schedule.default_location','')
    for row in entries:
        blocks.append({'start':minute(row['start']),'end':minute(row['end']),'kind':'course','label':row['name'],'location':location})
    for row in setting('schedule.routines',[]):
        start,end=minute(row['start']),minute(row['end']);spans=[(start,end)]
        for old in blocks:
            spans=[pair for a,b in spans for pair in ([(a,b)] if b<=old['start'] or a>=old['end'] else [(a,min(b,old['start'])),(max(a,old['end']),b)]) if pair[0]<pair[1]]
        for a,b in spans:blocks.append({'start':a,'end':b,'kind':row['kind'],'label':row['label'],'location':row['location']})
    blocks.sort(key=lambda row:row['start']);result=[];cursor=0
    for row in blocks:
        if row['start']>cursor:result.append({'start':cursor,'end':row['start'],'kind':'free','label':'未安排','location':location})
        result.append(row);cursor=row['end']
    if cursor<1440:result.append({'start':cursor,'end':1440,'kind':'free','label':'未安排','location':location})
    return result


def usage_cost(usage,fallback):
    total=getattr(usage,'prompt_tokens',None);output=getattr(usage,'completion_tokens',None)
    cached=getattr(getattr(usage,'prompt_tokens_details',None),'cached_tokens',None)
    if cached is None:cached=getattr(usage,'prompt_cache_hit_tokens',0) or 0
    if any(type(n) is not int or n<0 for n in (total,output,cached)) or cached>total or total+output==0:return fallback
    return price_tokens(total,output,cached)
