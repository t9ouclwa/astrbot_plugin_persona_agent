"""Retired batch QQ summaries. Historical receipts remain in the database."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text

class BilibiliDigest:

    def __init__(self, plugin, data):
        self.plugin = plugin
        self.data = data

    async def tick(self):
        return None
