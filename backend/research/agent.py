"""The research tool loop.

A synchronous rewrite of backend/ai/learning_verification.py's `build_case`.
That one is async because MCP is; these tools are plain Python functions, so
the asyncio machinery buys nothing and is dropped entirely.

Two shape decisions worth knowing:

**Tool turns are not streamed.** llama-server assembles OpenAI-shaped
`tool_calls` by running a grammar over the model's own native call notation,
choosing the parser from its chat template. Reassembling partial tool-call
deltas out of that parser across chunks is the kind of thing that works in
testing and silently drops an argument in production. Tool turns stay blocking
and capped.

**Gathering and answering are separate turns.** This loop only collects
evidence; the caller produces the answer in its own turn, which is what lets
the discussion endpoint stream the prose while the gathering stays blocking.

`checkpoint` is called before every model call and every tool call. That single
hook is where "yield to the user" and "stop when cancelled" both live, which
makes both testable in one place.

`deadline` is checked in the same two places, and is deliberately *not* part of
`checkpoint`: a checkpoint raises, and running out of time is not a failure.
Everything bounding this loop before it was a count -- turns, fetches, tokens --
so a run that took an hour was inside every limit it had. Hitting the deadline
stops gathering and reports `timed_out`; what to do with a half-gathered run is
the caller's decision, and both callers answer the same way (see
backend/delegate/deep_research.py's salvage synthesis).
"""
import json
import logging
import re
import time
from types import SimpleNamespace

from backend.ai.llm import chat_tool_turn
from backend.ai.service import InferencePaused
from backend.ai.mcp_client import serialize_tool_calls
from backend.research import web, wiki

logger = logging.getLogger(__name__)

# Measured against Gemma 4, which called one tool per turn far more often than
# it batched, and spent the first few orienting — a wiki_list and two wiki_reads
# before the web was touched at all. At 6 the budget ran out mid-search, which is
# why the loop never got as far as reading a page: a live run that ends in a
# fetch needed 8. Kept at 12 across the swap to Qwen3.6 because it is a ceiling,
# not a target — a model that batches its calls simply finishes sooner. Worth
# re-observing on a live run: if Qwen consistently ends well under it, the
# headroom is free, and if it ever hits 12 the number was tuned for the wrong
# model.
MAX_TOOL_TURNS = 12
# Tool-selection turns are short by construction — a few tokens of reasoning
# and a call. Capping them keeps the worst-case overlap with an interactive
# chat message to a few seconds rather than the 1800s client timeout.
TURN_MAX_TOKENS = 768
# Per run, across all turns. Stops a loop that keeps finding one more link.
MAX_FETCHES = 12


class Cancelled(RuntimeError):
    """The run was cancelled between steps."""


ALL_TOOLS = web.TOOLS + wiki.TOOLS

# Maps to the owning *module*, not to a bound function: `run_tool` is looked up
# at call time so the handler stays swappable (and patchable in tests) rather
# than frozen at import.
#
# Passed as a parameter rather than read from module scope, because this loop is
# shared: the chat delegate (backend/delegate/) drives it with a different
# toolbox entirely. Defaulting to the research map keeps every existing caller
# unchanged.
_DISPATCH = {
    'web_search': web,
    'web_fetch': web,
    'wiki_list': wiki,
    'wiki_search': wiki,
    'wiki_read': wiki,
}


def offline_toolbox() -> tuple[list[dict], dict]:
    """(tools, dispatch) for a pass with no internet: the library and the wiki.

    A function rather than a constant pair, because `offline_knowledge` reads
    settings at call time. It exists so the unattended research pass *names*
    what it wants: inheriting `ALL_TOOLS` by default is how that pass came to
    have web access nobody had decided to give it, and an unattended outbound
    request is exactly what a scheduled job should not make on its own.
    """
    from backend.offline_knowledge import tools as knowledge

    tools = knowledge.TOOLS + wiki.TOOLS
    dispatch = {t['function']['name']: knowledge for t in knowledge.TOOLS}
    dispatch.update({t['function']['name']: wiki for t in wiki.TOOLS})
    return tools, dispatch


def _noop(*args, **kwargs) -> None:
    return None


def deadline_from(seconds, outer: float | None = None) -> float | None:
    """A monotonic deadline `seconds` from now, never later than `outer`.

    The one place "an inner budget cannot outlive the outer one" is written
    down. A nested deep-research pass inside a chat reply must not still be
    searching after the reply's own budget is spent, and clamping at each call
    site is how one of them would end up not clamping.

    A non-positive or unusable `seconds` means "no deadline of my own" and
    returns `outer` unchanged, so disabling one budget cannot silently remove
    the one wrapping it.
    """
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return outer
    if seconds <= 0:
        return outer
    own = time.monotonic() + seconds
    return own if outer is None else min(own, outer)


def gather_events(
    system: str | None = None,
    user: str | None = None,
    *,
    initial_messages: list[dict] | None = None,
    tools: list[dict] | None = None,
    dispatch: dict | None = None,
    on_step=None,
    checkpoint=None,
    max_turns: int = MAX_TOOL_TURNS,
    max_fetches: int = MAX_FETCHES,
    deadline: float | None = None,
    ignore_unknown_tools: bool = False,
):
    """Generator form of the loop: yields ('step', event) as each tool call
    completes, then exactly one ('result', {...}) at the end.

    The SSE discussion endpoint needs this. With the blocking form below, every
    tool event only becomes available *after* gathering finishes — which is
    precisely the silent spinner the events exist to replace.

    `tools` and `dispatch` travel together — a tool the model can see but the
    dispatch can't run comes back as "Unknown tool", which reads to the model as
    a broken tool rather than as one it should not have called.

    `deadline` is a `time.monotonic()` absolute (see `deadline_from`), or None
    for the old unbounded behaviour.
    """
    yield from _loop(
        system, user, initial_messages=initial_messages,
        tools=tools, dispatch=dispatch, on_step=on_step,
        checkpoint=checkpoint, max_turns=max_turns, max_fetches=max_fetches,
        deadline=deadline, ignore_unknown_tools=ignore_unknown_tools,
    )


def gather(
    system: str | None = None,
    user: str | None = None,
    *,
    initial_messages: list[dict] | None = None,
    tools: list[dict] | None = None,
    dispatch: dict | None = None,
    on_step=None,
    checkpoint=None,
    max_turns: int = MAX_TOOL_TURNS,
    max_fetches: int = MAX_FETCHES,
    deadline: float | None = None,
    ignore_unknown_tools: bool = False,
) -> dict:
    """Blocking form, for the background worker where nothing is watching.

    Returns {messages, steps, sources, turns, truncated, timed_out}. `messages`
    is the full transcript, ready for the caller's answering turn.
    """
    result: dict = {}
    for kind, payload in gather_events(
        system, user, initial_messages=initial_messages,
        tools=tools, dispatch=dispatch, on_step=on_step,
        checkpoint=checkpoint, max_turns=max_turns, max_fetches=max_fetches,
        deadline=deadline, ignore_unknown_tools=ignore_unknown_tools,
    ):
        if kind == 'result':
            result = payload
    return result


# A tool name written as the turn's whole reply, the way the chat model writes
# one when the history has taught it that turns are text: `end_workday`,
# `[end_workday]`, `[today 12:06] end_workday`, `end_workday()`.
_STAMP = re.compile(r'^\[[^\]\n]*\d{1,2}:\d{2}\]\s*')
_BARE_NAME = re.compile(r'^[\[`(]*\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\(\s*\))?\s*[\]`)]*\.?$')


def bare_tool_call(content: str | None, tools: list[dict]):
    """The call a turn meant, when its entire content is a tool's name.

    Replayed against a production chat (three coach messages, then "i'm done
    with work"), Qwen answered the decision turn with the text
    `[today 12:06] end_workday` in four runs of five and no structured call —
    and the loop read that as closing prose and threw it away, so the reply
    went on to tell the user games were unlocked with nothing staged. Only a
    tool with no required arguments qualifies: a bare name says nothing about
    arguments, and guessing them is a different, worse repair. Returns an
    object shaped like an SDK tool call, or None.
    """
    text = _STAMP.sub('', (content or '').strip())
    match = _BARE_NAME.match(text)
    if not match:
        return None
    name = match.group(1)
    for tool in tools:
        fn = tool.get('function') or {}
        if fn.get('name') == name and not (fn.get('parameters') or {}).get('required'):
            return SimpleNamespace(id=f'repaired-{name}', type='function',
                                   function=SimpleNamespace(name=name, arguments='{}'))
    return None


def _loop(
    system: str | None,
    user: str | None,
    *,
    initial_messages: list[dict] | None = None,
    tools: list[dict] | None = None,
    dispatch: dict | None = None,
    on_step=None,
    checkpoint=None,
    max_turns: int = MAX_TOOL_TURNS,
    max_fetches: int = MAX_FETCHES,
    deadline: float | None = None,
    ignore_unknown_tools: bool = False,
):
    tools = tools if tools is not None else ALL_TOOLS
    dispatch = dispatch if dispatch is not None else _DISPATCH
    on_step = on_step or _noop
    checkpoint = checkpoint or _noop

    if initial_messages is not None:
        # A caller such as Chat already has a role-correct transcript. Copy the
        # dictionaries so appending tool turns here never mutates the prompt it
        # will later use for the streamed answer.
        messages = [dict(m) for m in initial_messages]
    else:
        if system is None or user is None:
            raise ValueError('system and user are required without initial_messages')
        messages = [
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user},
        ]
    steps: list[dict] = []
    sources: list[dict] = []
    evidence: list[dict] = []
    fetches = 0
    turns = 0
    truncated = True
    timed_out = False

    def out_of_time() -> bool:
        return deadline is not None and time.monotonic() >= deadline

    for _ in range(max_turns):
        if out_of_time():
            timed_out = True
            logger.info('Gathering hit its deadline after %d turn(s)', turns)
            break
        checkpoint()
        turns += 1
        try:
            msg, finish_reason = chat_tool_turn(messages, tools, max_tokens=TURN_MAX_TOKENS)
        except InferencePaused:
            # Paused, or the model server is not there: every later turn and
            # the answer after it would hit the same wall — against a machine
            # that hangs rather than refuses, one connect timeout each. Let the
            # caller's own "later" handling see it now.
            raise
        except Exception as e:
            logger.warning('Research tool turn failed: %s', e)
            steps.append({'tool': None, 'ok': False, 'error': str(e)})
            break

        tool_calls = getattr(msg, 'tool_calls', None)
        if not tool_calls:
            repaired = bare_tool_call(msg.content, tools)
            if repaired is not None and repaired.function.name in dispatch:
                logger.info('Turn wrote %s as text; running it as a call', repaired.function.name)
                msg = SimpleNamespace(content=None, tool_calls=[repaired])
                tool_calls = msg.tool_calls
        if tool_calls and ignore_unknown_tools:
            tool_calls = [call for call in tool_calls
                          if call.function.name in dispatch]
        if not tool_calls:
            messages.append({'role': 'assistant', 'content': msg.content or ''})
            # A turn stopped at TURN_MAX_TOKENS also arrives with no tool calls.
            # Reading that as "the model is finished" is how a run cut off
            # mid-sentence used to report itself as a complete one.
            truncated = finish_reason == 'length'
            if truncated:
                logger.info('Gathering turn hit the token ceiling; treating as truncated')
            break

        messages.append({
            'role': 'assistant',
            'content': msg.content,
            'tool_calls': serialize_tool_calls(tool_calls),
        })

        for call in tool_calls:
            name = call.function.name
            try:
                args = json.loads(call.function.arguments or '{}')
            except json.JSONDecodeError:
                args = {}

            if out_of_time():
                # Every call still gets a tool message, including the ones that
                # will never run: an assistant turn whose tool_calls have no
                # replies is a malformed exchange, and this transcript is
                # exactly what the caller's salvage turn is handed.
                timed_out = True
                text = 'Out of time for this run. Work with what you already have.'
                event = {'tool': name, 'arg': args.get('query') or args.get('url'),
                         'ok': False, 'error': 'out of time'}
            else:
                checkpoint()
                if name in ('web_fetch',) and fetches >= max_fetches:
                    text = 'Fetch budget for this run is exhausted. Work with what you have.'
                    event = {'tool': name, 'arg': args.get('url'), 'ok': False,
                             'error': 'fetch budget exhausted'}
                else:
                    if name == 'web_fetch':
                        fetches += 1
                    module = dispatch.get(name)
                    if module is None:
                        text, event = f'Unknown tool: {name}', {'tool': name, 'ok': False}
                    else:
                        text, event = module.run_tool(name, args)

            steps.append(event)
            on_step(event)
            yield ('step', event)
            # Sources are recorded from what was actually fetched, not from
            # what the model later claims it read.
            if event.get('tool') == 'web_fetch' and event.get('ok'):
                sources.append({'url': event.get('url'), 'title': event.get('title')})
            # A tool that wraps its own nested pass (e.g. the delegate's
            # deep_research) reports what it actually fetched as a `sources`
            # list on its own event rather than as a single url/title pair.
            elif event.get('sources'):
                sources.extend(event['sources'])
            if event.get('evidence'):
                evidence.append(event['evidence'])

            messages.append({
                'role': 'tool',
                'tool_call_id': call.id,
                'content': text,
            })

        if timed_out:
            break

    yield ('result', {
        'messages': messages,
        'steps': steps,
        'sources': sources,
        'evidence': evidence,
        'turns': turns,
        # True when the loop hit its turn budget rather than the model deciding
        # it had enough — the caller may want to say so.
        'truncated': truncated,
        # A stricter case of truncated: the wall clock ran out, so what is in
        # `messages` is everything this run will ever have. The caller is
        # expected to salvage an answer from it rather than report a failure.
        'timed_out': timed_out,
    })


def make_checkpoint(cancel=None, gate: bool = True):
    """The standard checkpoint: honour cancellation between steps.

    It used to also park here until the user went quiet. That job moved to
    backend/ai/service.py: the next turn's `slot()` blocks until no interactive
    call is running or waiting, so the wait now happens where the queue is,
    against the real state of the lane, rather than against an advisory flag
    this function had to poll. `gate` is kept as a parameter because callers
    pass it, but yielding to the user is no longer optional or this function's
    business — what remains here is the part only the caller knows: whether
    *this run* has been cancelled.
    """
    def checkpoint():
        if cancel is not None and cancel.is_set():
            raise Cancelled('research run cancelled')

    return checkpoint
