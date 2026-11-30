"""An optional single typo + correction, sampled once for eligible chat replies."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import random, re
PAIRS = [('比如', '不如'), ('应该', '应给'), ('今天', '今填'), ('感觉', '感决'), ('好像', '好想'), ('真的', '真得')]

def with_typo(text, probability=0.02, rng=random):
    if not 6 <= len(text) <= 120 or len(text.splitlines()) > 2:
        return text
    if re.search('https?://|\\d|密码|密钥|验证码|撤回|发群|吃完|中毒|生病|难受|医院|危险|死|AI|机器人', text, re.I):
        return text
    choices = [(correct, wrong) for correct, wrong in PAIRS if correct in text]
    if not choices or rng.random() >= probability:
        return text
    correct, wrong = rng.choice(choices)
    return text.replace(correct, wrong, 1) + '\n' + correct
