"""Compose persona text after AstrBot has resolved the native persona and tools."""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import json
from pathlib import Path
import re
DEFAULT = 'default'
GROUP = '当前角色-群聊'
OWNER = '当前角色- owner私聊'
FRIENDS = 'agent-private-friends'
SCENES = (GROUP, OWNER, FRIENDS)
HEADING = re.compile('(?m)^【[^】\\n]+】')
HEADER = '\n# Persona Instructions\n\n'

def sections(prompt):
    """Split dashboard-editable prose into heading, text and trailing spacing."""
    boundaries = list(HEADING.finditer(prompt))
    starts = [(m.start(), m.group()) for m in boundaries]
    if prompt and (not starts or starts[0][0] != 0):
        starts.insert(0, (0, ''))
    result = {}
    for i, (start, name) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(prompt)
        raw = prompt[start:end]
        content = raw.rstrip('\r\n')
        if name in result:
            return None
        result[name] = (content, raw[len(content):])
    return result

def compose(common, difference, layout):
    shared, extra = (sections(common), sections(difference))
    if shared is None or extra is None:
        return '\n\n'.join((part.strip('\n') for part in (common, difference) if part.strip()))
    blocks = {**shared, **extra}
    used = set()
    output = []
    for key, separator in layout:
        if key in blocks:
            output.append(blocks[key][0] + separator)
            used.add(key)
    for key, (part, separator) in blocks.items():
        if key not in used:
            if output and (not output[-1].endswith('\n\n')):
                output.append('\n' if output[-1].endswith('\n') else '\n\n')
            output.append(part + separator)
    return ''.join(output)

class ScenePersona:

    def __init__(self, manager, data):
        self.manager = manager
        self.path = Path(data) / 'scene_persona_layout.json'
        self.layout = None

    def inject(self, event, request, scene):
        if scene not in SCENES or event.get_extra('_trace_persona_id') != scene or getattr(request, '_agent_composed_persona', False):
            return False
        if self.layout is None:
            if not self.path.is_file():
                return False
            self.layout = json.loads(self.path.read_text(encoding='utf-8'))
        selected = self.manager.get_persona_v3_by_id(scene)
        common = self.manager.get_persona_v3_by_id(DEFAULT)
        if not selected or not common or (not common.get('prompt')):
            return False
        prompt = request.system_prompt or ''
        original = HEADER + selected['prompt'] + '\n'
        if prompt.count(original) != 1:
            return False
        combined = compose(common['prompt'], selected['prompt'], self.layout[scene])
        request.system_prompt = prompt.replace(original, HEADER + '[agent_persona_core]\n' + combined + '\n[/agent_persona_core]\n', 1)
        request._agent_composed_persona = True
        return True

def remove_repeated_static_rules(request):
    """Leave dynamic session evidence intact and collapse only identical rules."""
    if not getattr(request, '_agent_composed_persona', False):
        return
    from .casual_self_reference import RULE as self_rule
    from .error_repair import POLICY as repair_policy
    from .life_continuity import RULE as life_rule
    from .name_call import RULE as call_rule
    from .owner_dispatch import POLICY as dispatch_policy
    from .owner_topic_reply import POLICY as topic_policy
    from .person_identity import RULE as identity_rule
    from .taught_knowledge import RULE as knowledge_rule
    from .topic_recency import RULE as recency_rule
    text = request.system_prompt
    for rule in (self_rule, repair_policy, life_rule, call_rule, dispatch_policy, topic_policy, identity_rule, knowledge_rule, recency_rule):
        if text.count(rule) < 2:
            continue
        matches = list(re.finditer('(?m)^' + re.escape(rule) + '(?=\\n|$)', text))
        for match in reversed(matches[1:]):
            text = text[:match.start()] + text[match.end() + 1:]
    request.system_prompt = text
