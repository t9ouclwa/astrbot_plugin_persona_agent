"""Compatibility exports for the canonical shared retention implementation."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
try:
    from .agent_shared.memory import MemoryRetention, protected_reason, DAYS, ZONE, IDENTITY_FIELDS
except ImportError:
    from agent_shared.memory import MemoryRetention, protected_reason, DAYS, ZONE, IDENTITY_FIELDS
