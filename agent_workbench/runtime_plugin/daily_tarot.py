"""Persistent midnight tarot sender owned by AstrBot; no model or WebUI login."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import asyncio
from datetime import datetime, time as wall_time, timedelta
import json
import logging
from pathlib import Path
import secrets
import sqlite3
import time
from zoneinfo import ZoneInfo
ZONE = ZoneInfo('UTC')
GROUP = ''
BOT = ''
COMMAND = ''
LOG = logging.getLogger(__name__)

def window(day):
    times=[wall_time.fromisoformat(setting('scheduled_command.'+key)) for key in ('start','end')]
    return tuple(datetime.combine(day,t,calendar_zone()).timestamp() for t in times)

class DrawLedger:

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS daily_draw (\n          day TEXT PRIMARY KEY,group_id TEXT NOT NULL,command TEXT NOT NULL,\n          offset_seconds INTEGER NOT NULL CHECK(offset_seconds>=0 AND offset_seconds<86400),\n          target REAL NOT NULL,deadline REAL NOT NULL,state TEXT NOT NULL DEFAULT 'planned',\n          receipt TEXT NOT NULL DEFAULT '',attempted REAL,sent REAL,error TEXT NOT NULL DEFAULT '')")
        self.db.commit()

    def row(self, day):
        row = self.db.execute('SELECT * FROM daily_draw WHERE day=?', (str(day),)).fetchone()
        return dict(row) if row else None

    def ensure(self, day, randbelow=secrets.randbelow):
        old = self.row(day)
        if old:
            return old
        start,end = window(day)
        offset = randbelow(int(end-start))
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO daily_draw(day,group_id,command,offset_seconds,target,deadline) VALUES(?,?,?,?,?,?)', (day.isoformat(), setting('scheduled_command.group_id', ''), setting('scheduled_command.command', ''), offset, start + offset, end))
        return self.row(day)

    def upcoming(self, now):
        with self.db:
            self.db.execute("UPDATE daily_draw SET state='skipped',error='window_expired' WHERE state='planned' AND deadline<=?", (now,))
        local = datetime.fromtimestamp(now, calendar_zone())
        day = local.date()
        if now >= window(day)[1]:
            day += timedelta(days=1)
        return self.ensure(day)

    def compatible(self, row):
        start,end = window(datetime.fromisoformat(row['day']).date())
        return row['group_id'] == setting('scheduled_command.group_id', '') and row['command'] == setting('scheduled_command.command', '') and (row['target'] == start + row['offset_seconds']) and (row['deadline'] == end)

    def finish(self, day, state, *, receipt='', error='', now=None):
        with self.db:
            self.db.execute("UPDATE daily_draw SET state=?,receipt=?,error=?,sent=? WHERE day=? AND state IN ('planned','attempting')", (state, receipt, error, now if state == 'sent' else None, str(day)))

    def claim(self, day, now):
        with self.db:
            return self.db.execute("UPDATE daily_draw SET state='attempting',attempted=? WHERE day=? AND state='planned'", (now, str(day))).rowcount == 1

    def close(self):
        self.db.close()

class NativeTarotTransport:

    def __init__(self, plugin):
        self.plugin = plugin
        self.client = None
        self.platform = ''

    def available(self):
        for adapter in self.plugin.context.platform_manager.get_insts():
            try:
                if adapter.meta().name != 'aiocqhttp':
                    continue
                client = adapter.get_client()
                if setting('connections.bot_id', '') not in {str(k) for k in getattr(client, '_wsr_api_clients', {})}:
                    continue
                return (client, str(adapter.meta().id))
            except (AttributeError, TypeError):
                continue
        return (None, '')

    @staticmethod
    def unwrap(value):
        if not isinstance(value, dict) or value.get('status') == 'failed' or value.get('retcode', 0) not in (0, None):
            raise RuntimeError('native_action_failed')
        return value.get('data', value)

    async def rpc(self, action, **params):
        result = await asyncio.wait_for(self.client.call_action(action, self_id=setting('connections.bot_id', ''), **params), 5)
        return self.unwrap(result)

    async def prepare(self):
        self.client, self.platform = self.available()
        if not self.client:
            raise RuntimeError('adapter_not_connected')
        info = await self.rpc('get_login_info')
        if str(info.get('user_id')) != setting('connections.bot_id', ''):
            raise RuntimeError('wrong_bot_account')
        state = await self.rpc('get_status')
        if state.get('online') is not True:
            raise RuntimeError('qq_not_online')
        group = await self.rpc('get_group_info', group_id=int(setting('scheduled_command.group_id', '')))
        if str(group.get('group_id')) != setting('scheduled_command.group_id', ''):
            raise RuntimeError('group_not_found')
        return True

    async def send(self, guard):
        session = self.platform + ':GroupMessage:' + setting('scheduled_command.group_id', '')

        async def native():
            if not guard():
                raise RuntimeError('send_time_expired')
            return await asyncio.wait_for(self.client.call_action('send_group_msg', self_id=setting('connections.bot_id', ''), group_id=int(setting('scheduled_command.group_id', '')), message=[{'type': 'text', 'data': {'text': setting('scheduled_command.command', '')}}]), 10)
        ran, result = await self.plugin.outbound.run('scheduled_tarot', session, native, guard=guard)
        if not ran:
            raise RuntimeError('submission_cancelled')
        data = self.unwrap(result)
        receipt = str(data.get('message_id') or '')
        if not receipt or receipt == '0':
            raise RuntimeError('missing_native_receipt')
        return receipt

class DailyTarotScheduler:

    def __init__(self, plugin, data, *, transport=None, clock=time.time):
        self.plugin = plugin
        self.data = Path(data)
        self.ledger = DrawLedger(self.data / 'daily_tarot.sqlite3')
        self.transport = transport or NativeTarotTransport(plugin)
        self.clock = clock
        self.task = None
        self.stopping = False
        self.prepared_day = ''
        self.checked = 0
        self.last_error = ''
        self.last_tick = 0

    def enabled(self):
        if not live() or not enabled('scheduled_command') or not all(setting('scheduled_command.'+key,'') for key in ('command','start','end')):
            return False
        cfg = self.plugin.config
        return bool(cfg.get('enabled', True) and cfg.get('daily_tarot_enabled', False) and (setting('scheduled_command.group_id', '') in {str(x) for x in cfg.get('group_ids', [])}))

    def start(self):
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.watch())
        return self.task

    async def tick(self):
        now = self.clock()
        self.last_tick = now
        if not self.enabled():
            return 20
        row = self.ledger.upcoming(now)
        if row['state'] != 'planned':
            return 20
        if not self.ledger.compatible(row):
            self.ledger.finish(row['day'], 'skipped', error='schedule_mismatch')
            return 20
        remaining = row['target'] - now
        if remaining > 30:
            return min(20, remaining - 30)
        if now >= row['deadline'] or remaining < -2:
            self.ledger.finish(row['day'], 'skipped', error='missed_selected_time')
            return 20
        if self.prepared_day != row['day'] or now - self.checked > 20:
            try:
                await self.transport.prepare()
                self.prepared_day = row['day']
                self.checked = self.clock()
                self.last_error = ''
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = type(exc).__name__
                return 0.5 if remaining <= 1 else min(2, remaining)
        now = self.clock()
        if now < row['target']:
            return min(20, row['target'] - now)

        def guard():
            at = self.clock()
            return self.enabled() and row['target'] <= at < row['deadline'] and (at - row['target'] <= 2) and (not self.stopping)
        if not guard():
            self.ledger.finish(row['day'], 'skipped', error='send_time_expired')
            return 20
        if not self.ledger.claim(row['day'], now):
            return 20
        try:
            receipt = await self.transport.send(guard)
            self.ledger.finish(row['day'], 'sent', receipt=receipt, now=self.clock())
            self.last_error = ''
            LOG.info('[AgentTarot] daily command delivered; Beijing date=%s native receipt recorded', row['day'])
        except BaseException as exc:
            self.ledger.finish(row['day'], 'uncertain', error=type(exc).__name__)
            self.last_error = type(exc).__name__
            if isinstance(exc, asyncio.CancelledError):
                raise
            LOG.warning('[AgentTarot] send not confirmed; no automatic retry; Beijing date=%s', row['day'])
        return 20

    def snapshot(self):
        rows = self.ledger.db.execute('SELECT * FROM daily_draw ORDER BY day DESC LIMIT 2').fetchall()
        return {'enabled': self.enabled(), 'executor': 'astrbot_plugin', 'timezone': 'UTC', 'task_running': bool(self.task and (not self.task.done())), 'last_tick': self.last_tick, 'last_error': self.last_error, 'native_ready_checked_at': self.checked, 'plans': [{'day': r['day'], 'state': r['state'], 'target_local': datetime.fromtimestamp(r['target'], calendar_zone()).isoformat(timespec='seconds'), 'offset_seconds': r['offset_seconds'], 'receipt': r['receipt']} for r in rows]}

    def write_status(self):
        path = self.data / 'daily_tarot_status.json'
        temp = path.with_suffix('.json.new')
        temp.write_text(json.dumps(self.snapshot(), ensure_ascii=False), encoding='utf-8')
        temp.replace(path)

    async def watch(self):
        LOG.info('[AgentTarot] native scheduler started; configured local time window; no model calls')
        while not self.stopping:
            delay = 20
            try:
                if self.enabled() and (not self.checked):
                    try:
                        await self.transport.prepare()
                        self.checked = self.clock()
                        self.last_error = ''
                        LOG.info('[AgentTarot] native QQ account and target group verified (read-only)')
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        self.last_error = type(exc).__name__
                delay = await self.tick()
                self.write_status()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = type(exc).__name__
                LOG.warning('[AgentTarot] scheduler check deferred (%s); existing send claims retained', type(exc).__name__)
            await asyncio.sleep(max(0.05, min(20, delay)))

    async def stop(self):
        self.stopping = True
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        self.ledger.close()
