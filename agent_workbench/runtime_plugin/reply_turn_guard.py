"""Expose only terminal assistant prose; preserve native tool-call history.

The host emits assistant prose before executing tools. Filtering display events,
not the LLMResponse, preserves arguments, reasoning fields and result pairing.
"""
from .runtime_config import model_name, calendar_zone, budget_zone, price_tokens, reservation_cost, model_host, provider_ready, enabled, live, setting, persona_text
import logging
log = logging.getLogger(__name__)

class ReplyTurnGuard:

    def __init__(self, allowed, on_silent=None):
        self.allowed = allowed
        self.on_silent = on_silent
        self.hooks = []

    def active(self, runner):
        event = getattr(getattr(getattr(runner, 'run_context', None), 'context', None), 'event', None)
        return bool(event is not None and self.allowed(event))

    def install(self):
        from astrbot.core.agent.runners.tool_loop_agent_runner import ToolLoopAgentRunner
        from astrbot.core.agent.runners.base import AgentResponse
        guard = self
        original_iter = ToolLoopAgentRunner._iter_llm_responses
        original_step = ToolLoopAgentRunner.step

        async def iterate(runner, *args, **kwargs):
            active = guard.active(runner)
            source = original_iter(runner, *args, **kwargs)
            try:
                async for response in source:
                    if active and getattr(response, 'is_chunk', False):
                        continue
                    yield response
            finally:
                await source.aclose()

        async def step(runner, *args, **kwargs):
            active = guard.active(runner)
            source = original_step(runner, *args, **kwargs)
            emitted = False
            aborted = False
            try:
                async for result in source:
                    if active and result.type == 'llm_result':
                        if not runner.done():
                            log.info('[AgentReplyTurn] withheld tool-round assistant prose; tools continue before final delivery')
                            continue
                        if getattr(result.data.get('chain'), 'type', '') != 'reasoning':
                            emitted = True
                        yield result
                        if runner.streaming and getattr(result.data.get('chain'), 'type', '') != 'reasoning':
                            yield AgentResponse(type='streaming_delta', data=result.data)
                    else:
                        yield result
            except BaseException:
                aborted = True
                raise
            finally:
                await source.aclose()
                if active and (not emitted) and (runner.done() or aborted) and guard.on_silent:
                    guard.on_silent(runner.run_context.context.event)
        for cls, name, old, new in [(ToolLoopAgentRunner, '_iter_llm_responses', original_iter, iterate), (ToolLoopAgentRunner, 'step', original_step, step)]:
            setattr(cls, name, new)
            self.hooks.append((cls, name, old, new))
        log.info('[AgentReplyTurn] terminal response gate and scoped send completion guards ready')

    def stop(self):
        for cls, name, old, new in reversed(self.hooks):
            if getattr(cls, name) is new:
                setattr(cls, name, old)
        self.hooks.clear()
