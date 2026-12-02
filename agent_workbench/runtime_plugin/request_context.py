"""Request-scoped hints through AstrBot's provider-only content-part API.

Never edit ProviderRequest.contexts, the current prompt, or native history here.
Keys make repeated hook calls idempotent; we only update parts owned by us.
"""
try:
    from astrbot.api.agents import TextPart
except ImportError:  # AstrBot 4.24–4.29 public equivalent.
    from astrbot.core.agent.message import TextPart


def _parts(request):
    parts = getattr(request, '_persona_context_parts', None)
    if parts is None:
        parts = {}
        request._persona_context_parts = parts
    if getattr(request, 'extra_user_content_parts', None) is None:
        request.extra_user_content_parts = []
    return parts


def clear_hints(request, namespace):
    """Clear only this component's temporary parts, never another plugin's."""
    parts = _parts(request)
    owned = [part for key, part in parts.items() if key.startswith(namespace + ':')]
    request.extra_user_content_parts[:] = [
        part for part in request.extra_user_content_parts
        if not any(part is own for own in owned)
    ]
    for key in list(parts):
        if key.startswith(namespace + ':'):
            del parts[key]


def set_hint(request, key, text):
    """Append relevant runtime evidence without persisting it in conversation."""
    parts = _parts(request)
    text = str(text or '').strip()
    if not text:
        return
    if key in parts:
        parts[key].text = text
        return
    part = TextPart(text=text).mark_as_temp()
    request.extra_user_content_parts.append(part)
    parts[key] = part


def append_notes(request, namespace, notes):
    for index, note in enumerate(notes):
        set_hint(request, f'{namespace}:{index}', note['content'])


def hint_texts(request):
    return [part.text for part in getattr(request, '_persona_context_parts', {}).values()]


def append_persona(request, text):
    """Only stable, configured persona text belongs in the system prefix."""
    if not getattr(request, '_persona_configured_role_added', False):
        request.system_prompt = (request.system_prompt or '') + '\n' + text
        request._persona_configured_role_added = True
