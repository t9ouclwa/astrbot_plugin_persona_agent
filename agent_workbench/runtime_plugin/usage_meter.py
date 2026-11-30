"""Book actual reported usage by call source, with no content or identifiers."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
from contextvars import ContextVar
import logging
from pathlib import Path
import sqlite3
import time
USAGE_SOURCE = ContextVar('agent_usage_source', default='')
LOG = logging.getLogger(__name__)

async def tagged(source, call, **kwargs):
    token = USAGE_SOURCE.set(source)
    try:
        return await call(**kwargs)
    finally:
        USAGE_SOURCE.reset(token)

class UsageLedger:

    def __init__(self, path):
        self.path = Path(path)
        with sqlite3.connect(self.path, timeout=2) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS usage (\n                id INTEGER PRIMARY KEY, at REAL NOT NULL, category TEXT NOT NULL,\n                model TEXT NOT NULL, uncached_input INTEGER, cached_input INTEGER,\n                output INTEGER, state TEXT NOT NULL\n            )')

    def record(self, category, model, response):
        usage = getattr(response, 'usage', None)
        if usage is None:
            values = (None, None, None)
        elif hasattr(usage, 'prompt_tokens'):
            total = usage.prompt_tokens
            details = getattr(usage, 'prompt_tokens_details', None)
            cached = getattr(details, 'cached_tokens', None)
            if cached is None:
                cached = getattr(usage, 'prompt_cache_hit_tokens', 0) or 0
            if isinstance(total, int) and isinstance(cached, int):
                cached = min(total, max(0, cached))
                values = (total - cached, cached, getattr(usage, 'completion_tokens', None))
            else:
                values = (None, None, None)
        else:
            values = tuple((getattr(usage, name, None) for name in ('input_other', 'input_cached', 'output')))
        measured = all((isinstance(value, int) and value >= 0 for value in values)) and any(values)
        try:
            with sqlite3.connect(self.path, timeout=0.2) as db:
                db.execute('INSERT INTO usage(at,category,model,uncached_input,cached_input,output,state) VALUES(?,?,?,?,?,?,?)', (time.time(), category, model, *(values if measured else (None, None, None)), 'reported' if measured else 'unknown'))
        except sqlite3.Error:
            LOG.warning('Model usage could not be saved')
