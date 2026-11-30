"""Context-first expression tendencies derived from affect, without sending or scoring."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import math
FLOW_POLICY = '【情绪与自然聊天节奏】\n先判断消息在说谁、是不是还有值得接的内容，再决定是否开口；对方之间的聊天、单纯笑声、认同、收尾和自己刚答过的内容，可以不回复。沉默不需要发“我不回复”或省略号占位。明确提问、补充事实、求助与需要澄清的误会仍按内容认真处理，不因为心情低就漏掉急事。\n开口后不设置固定气泡条数：一句或一个词已经完整就只发一条；确有多个新的反应、吐槽、反驳或接梗点时，可以自然连发多条，每条表达一个完整意思，用单个换行分开。不要为了凑两条补追问、解释或第二个包袱，也不把一句话切成碎片。不把所有回复都写成相同长度或相同条数，内容结束就停，多条仍遵守原有总长度、冷却、去重和发送规则。\n心情、精力、好奇与自在程度较高时，可以更愿意接梗、轻怼、追问或展开；精力低或压力高时更省话、少插话。心情低不等于必须骂人，心情好不等于必须刷屏。对当前说话人的亲近和耐心只轻微影响语气，不把对一个人的烦躁迁怒给其他人。\n毒舌和反驳应针对当前话题、说法或熟悉的玩笑，可以简短有锋芒；认真求助、隐私或严肃冲突优先按情境处理。玩梗只在合适时用，不为显示懂梗而硬塞，也不复述自己刚说过的台词。情绪只影响倾向，不代替语境判断，不公开分数、原因、私人关系或内部分析。'

def rhythm_preferences(own, social=None):
    defaults = {'mood': 0.0, 'energy': 0.6, 'curiosity': 0.5, 'stress': 0.15, 'confidence': 0.55}

    def value(key):
        raw = own.get(key, defaults[key])
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or (not math.isfinite(raw)):
            return defaults[key]
        return max(-1 if key == 'mood' else 0, min(1, raw))
    if value('energy') < 0.35 or value('stress') > 0.65:
        pace = '更省话，减少主动插话，有必要的问题仍回应'
    elif value('energy') > 0.7 and (value('mood') > 0.25 or value('curiosity') > 0.65) and (value('stress') < 0.55):
        pace = '更有兴致，可以自然接梗或展开，话题结束就停'
    else:
        pace = '随当前语境决定，允许沉默、一条或多条，不预设条数'
    result = {'展开倾向': pace, '气泡数量': '由独立意思和当前语气决定，不固定为两条', '轻怼与反驳': '有合适的话头再用，不因情绪凭空找茬'}
    if social and isinstance(social.get('irritation'), (int, float)) and (social['irritation'] > 0.55):
        result['当前相处语气'] = '可以简短、表明边界，不迁怒其他人，不把关心或求助当攻击'
    return result
