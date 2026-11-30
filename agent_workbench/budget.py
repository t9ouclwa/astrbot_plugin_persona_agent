"""Transactional reservations; unknown calls retain their original-day reservation."""
from contextlib import closing
from datetime import datetime,timedelta
import json,math,time
from zoneinfo import ZoneInfo


class BudgetExceeded(RuntimeError):pass


def interval(config,at):
    date=datetime.fromtimestamp(at,ZoneInfo(config['budget']['timezone'])).replace(hour=0,minute=0,second=0,microsecond=0)
    return date.timestamp(),(date+timedelta(days=1)).timestamp()


class BudgetGate:
    def __init__(self,store):self.store=store

    def reserve(self,request_id,kind,input_bound,output_bound,now=None):
        if any(type(n) is not int or n<0 for n in (input_bound,output_bound)):raise ValueError('Invalid token bounds')
        at=time.time() if now is None else now
        with closing(self.store.connect()) as db,db:
            db.execute('BEGIN IMMEDIATE')
            prior=db.execute('SELECT * FROM budget_calls WHERE id=?',(request_id,)).fetchone()
            if prior:return {**dict(prior),'reused':True}
            row=db.execute('SELECT revision,payload FROM config WHERE id=1').fetchone();config=json.loads(row['payload'])
            prices=config['model'];a,b=interval(config,at)
            used=db.execute('SELECT coalesce(sum(cost),0) FROM budget_calls WHERE created>=? AND created<?',(a,b)).fetchone()[0]
            used+=db.execute('SELECT coalesce(sum(cost_micro),0) FROM usage WHERE created>=? AND created<? AND id NOT IN (SELECT id FROM budget_calls)',(a,b)).fetchone()[0]
            rate={'input':prices['input_per_million'],'cached':prices['cached_input_per_million'],'output':prices['output_per_million']}
            reserved=math.ceil(input_bound*rate['input']+output_bound*rate['output'])
            if config['budget']['cost_limit_enabled'] and used+reserved>round(config['budget']['daily_limit']*1_000_000):raise BudgetExceeded('daily_budget_exhausted')
            token_reserve=input_bound+output_bound
            token_used=db.execute('SELECT coalesce(sum(token_cost),0) FROM budget_calls WHERE created>=? AND created<?',(a,b)).fetchone()[0]
            if config['budget']['token_limit_enabled'] and token_used+token_reserve>config['budget']['daily_token_limit']:raise BudgetExceeded('daily_token_limit_exhausted')
            db.execute('INSERT INTO budget_calls(id,kind,created,reserved,cost,state,revision,prices,token_reserved,token_cost) VALUES(?,?,?,?,?,?,?,?,?,?)',
                       (request_id,kind,at,reserved,reserved,'reserved',row['revision'],json.dumps(rate),token_reserve,token_reserve))
            return {'id':request_id,'reserved':reserved,'cost':reserved,'created':at,'state':'reserved','reused':False}

    def settle(self,request_id,usage):
        with closing(self.store.connect()) as db,db:
            row=db.execute('SELECT * FROM budget_calls WHERE id=?',(request_id,)).fetchone()
            if not row:raise ValueError('reservation_missing')
            if row['state']=='settled':return row['cost']
            total=getattr(usage,'prompt_tokens',None);output=getattr(usage,'completion_tokens',None)
            details=getattr(usage,'prompt_tokens_details',None)
            cached=getattr(details,'cached_tokens',None)
            if cached is None:cached=getattr(usage,'prompt_cache_hit_tokens',0) or 0
            valid=all(type(n) is int and n>=0 for n in (total,output,cached)) and total+output>0 and cached<=total
            if not valid:
                db.execute("UPDATE budget_calls SET state='unknown_usage' WHERE id=?",(request_id,));return row['cost']
            rates=json.loads(row['prices'])
            cost=math.ceil((total-cached)*rates['input']+cached*rates['cached']+output*rates['output'])
            db.execute("UPDATE budget_calls SET cost=?,token_cost=?,input_tokens=?,output_tokens=?,cached_tokens=?,state='settled' WHERE id=?",(cost,total+output,total,output,cached,request_id))
            return cost

    def uncertain(self,request_id):
        with closing(self.store.connect()) as db,db:
            db.execute("UPDATE budget_calls SET state='unknown_result' WHERE id=? AND state='reserved'",(request_id,))

    def cancel_before_dispatch(self,request_id):
        with closing(self.store.connect()) as db,db:
            db.execute("UPDATE budget_calls SET cost=0,token_cost=0,state='not_dispatched' WHERE id=? AND state='reserved'",(request_id,))
