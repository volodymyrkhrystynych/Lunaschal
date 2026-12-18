"""Splitting a streamed completion into its content and thinking channels.

Reasoning reaches us two different ways depending on how llama-server was
launched — a separate `reasoning_content` field, or inline in `content` wrapped
in a <think> block — and which one you get is a property of the server's flags,
not of the request. The inline case is the hard one: the tags arrive split
across chunks, so there is no complete string to regex against until the stream
is over, by which point the answer should already be on screen.
"""
from types import SimpleNamespace

import pytest

from backend.ai import llm


def _chunk(content=None, reasoning=None, finish_reason=None):
    delta = SimpleNamespace(content=content, reasoning_content=reasoning)
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=delta, finish_reason=finish_reason)]
    )


@pytest.fixture
def stream(monkeypatch):
    """Feed chat_stream_events a fixed sequence of chunks."""
    def feed(chunks):
        class FakeCompletions:
            def create(self, **kwargs):
                return iter(chunks)

        monkeypatch.setattr(llm, 'get_provider_config', lambda: {})
        monkeypatch.setattr(llm, 'get_model', lambda c: 'qwen36')
        monkeypatch.setattr(llm, 'default_generation_opts',
                            lambda: {'thinking': True, 'max_tokens': 100})
        monkeypatch.setattr(llm, 'get_llama_client', lambda c: SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions())))
        return list(llm.chat_stream_events([{'role': 'user', 'content': 'hi'}]))
    return feed


def _joined(events, kind):
    return ''.join(text for k, text in events if k == kind)


def test_a_reply_with_no_thinking_is_all_content(stream):
    events = stream([_chunk('Hello'), _chunk(' there')])
    assert _joined(events, 'content') == 'Hello there'
    assert _joined(events, 'thinking') == ''


def test_the_reasoning_content_field_is_labelled_thinking(stream):
    events = stream([_chunk(reasoning='weighing it'), _chunk('Hello')])
    assert _joined(events, 'thinking') == 'weighing it'
    assert _joined(events, 'content') == 'Hello'


def test_an_inline_think_block_is_split_out(stream):
    events = stream([_chunk('<think>pondering</think>Hello')])
    assert _joined(events, 'thinking') == 'pondering'
    assert _joined(events, 'content') == 'Hello'


def test_think_tags_split_across_chunks_are_still_recognised(stream):
    """The failure this guards: '<' emitted as answer text because the rest of
    the tag hadn't arrived yet, leaving '<think>' rendered in the reply."""
    events = stream([
        _chunk('<'), _chunk('think'), _chunk('>'),
        _chunk('pond'), _chunk('ering'),
        _chunk('</'), _chunk('think'), _chunk('>'),
        _chunk('Hello'),
    ])
    assert _joined(events, 'content') == 'Hello'
    assert _joined(events, 'thinking') == 'pondering'


def test_a_lone_angle_bracket_is_not_swallowed(stream):
    """Holding back a possible partial tag must not lose text that turns out
    to be ordinary prose — '5 < 6' has to survive."""
    events = stream([_chunk('5 <'), _chunk(' 6 is true')])
    assert _joined(events, 'content') == '5 < 6 is true'


def test_a_trailing_partial_tag_is_flushed_at_the_end(stream):
    """A stream that ends mid-tag must still emit what it was holding."""
    events = stream([_chunk('Hello <thi')])
    assert _joined(events, 'content') == 'Hello <thi'


def test_an_unclosed_think_block_stays_thinking(stream):
    """Better to withhold a fragment as reasoning than to render a half-finished
    thought as the answer."""
    events = stream([_chunk('<think>still going')])
    assert _joined(events, 'content') == ''
    assert _joined(events, 'thinking') == 'still going'


def test_chat_stream_deltas_yields_only_the_answer(stream, monkeypatch):
    """Every existing caller wants the answer alone and must not have to filter
    the thinking back out."""
    def feed_deltas(chunks):
        class FakeCompletions:
            def create(self, **kwargs):
                return iter(chunks)

        monkeypatch.setattr(llm, 'get_provider_config', lambda: {})
        monkeypatch.setattr(llm, 'get_model', lambda c: 'qwen36')
        monkeypatch.setattr(llm, 'default_generation_opts',
                            lambda: {'thinking': True, 'max_tokens': 100})
        monkeypatch.setattr(llm, 'get_llama_client', lambda c: SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions())))
        return ''.join(llm.chat_stream_deltas([{'role': 'user', 'content': 'hi'}]))

    assert feed_deltas([
        _chunk('<think>pondering</think>'), _chunk(reasoning='more'), _chunk('Hello'),
    ]) == 'Hello'


def test_chunks_without_choices_are_skipped(stream):
    """llama-server emits a final usage-only chunk with an empty choices list."""
    events = stream([_chunk('Hi'), SimpleNamespace(choices=[])])
    assert _joined(events, 'content') == 'Hi'


def test_a_reply_cut_off_at_the_ceiling_says_so(stream):
    """The empty-reply case: a thinking model can spend the whole max_tokens
    budget inside one <think> block and stop before writing a word of answer.
    On the wire that is a perfectly successful stream carrying no content —
    only `finish_reason` tells it apart from a model with nothing to say."""
    events = stream([
        _chunk('<think>going round in circles'),
        _chunk(finish_reason='length'),
    ])
    assert _joined(events, 'content') == ''
    assert _joined(events, 'thinking') == 'going round in circles'
    assert events[-1] == ('truncated', True)


def test_a_reply_that_finished_normally_is_not_flagged(stream):
    events = stream([_chunk('Hello'), _chunk(finish_reason='stop')])
    assert [k for k, _ in events] == ['content']


def test_native_tool_call_notation_never_reaches_the_reply(stream):
    """Observed in production: the answering turn carries no `tools=`, so
    llama-server has no grammar to rebuild `tool_calls` with and the model's own
    notation lands in `content`. A whole reply came through as
    `<tool_call><function=remember>…`, rendered as the assistant's message,
    while the calls it repeated had already been staged on the decision turn."""
    events = stream([
        _chunk('Logged that. '),
        _chunk('<tool_call>\n<function=remember>\n<parameter=content>\n'),
        _chunk('platzok\n</parameter>\n</function>\n</tool_call>'),
        _chunk(' Anything else?'),
    ])
    assert _joined(events, 'content') == 'Logged that.  Anything else?'
    assert '<tool_call>' not in _joined(events, 'content')


def test_a_reply_that_is_nothing_but_a_tool_call_comes_back_empty(stream):
    """Empty is the honest answer: nothing here can execute the call, and
    printing a request the app silently ignored is worse than printing
    nothing. ChatPanel renders the empty reply as "No reply"."""
    events = stream([
        _chunk('<tool_call>\n<function=propose_food_log>\n'),
        _chunk('<parameter=dish>\nplatzok\n</parameter>\n</function>\n</tool_call>'),
    ])
    assert _joined(events, 'content') == ''


def test_a_tool_call_tag_split_across_chunks_is_still_caught(stream):
    """The same hazard the <think> handling exists for — and the two share a
    '<t' prefix, so the hold-back has to cover the longer of them."""
    events = stream([
        _chunk('Done. <'), _chunk('tool'), _chunk('_call>'),
        _chunk('<function=remember>x</function>'),
        _chunk('</tool'), _chunk('_call>'), _chunk(' Bye.'),
    ])
    assert _joined(events, 'content') == 'Done.  Bye.'


def test_an_unclosed_tool_call_takes_the_rest_of_the_reply(stream):
    """Half a call is no more printable than a whole one — the same stance the
    unclosed <think> block gets."""
    events = stream([_chunk('Sure. <tool_call>\n<function=remember>')])
    assert _joined(events, 'content') == 'Sure. '


def test_ordinary_prose_with_a_lone_angle_bracket_still_survives(stream):
    """Two markers now share the '<t' prefix; holding back for both must not
    swallow text that turns out to be prose."""
    events = stream([_chunk('5 <'), _chunk(' 6 and 7 <t'), _chunk('han 8')])
    assert _joined(events, 'content') == '5 < 6 and 7 <than 8'


def test_thinking_is_still_split_out_alongside_the_tool_call_handling(stream):
    events = stream([
        _chunk('<think>pondering</think>'),
        _chunk('Answer.'),
        _chunk('<tool_call>noise</tool_call>'),
    ])
    assert _joined(events, 'thinking') == 'pondering'
    assert _joined(events, 'content') == 'Answer.'


def test_a_call_names_the_model_current_when_it_was_admitted(monkeypatch):
    """The away profile swaps the chat model while calls queue behind it
    (`service.exclusive`); a queued call that still named the old alias would
    make the router load it back beside the new one."""
    sent = []

    class FakeCompletions:
        def create(self, **kwargs):
            sent.append(kwargs['model'])
            return iter([_chunk('ok', finish_reason='stop')])

    models = iter(['qwen4', 'qwen4-away', 'qwen4', 'qwen4-away'])
    monkeypatch.setattr(llm, 'get_provider_config', lambda: {})
    monkeypatch.setattr(llm, 'get_model', lambda c: next(models))
    monkeypatch.setattr(llm, 'default_generation_opts', lambda: {'thinking': False, 'max_tokens': 10})
    monkeypatch.setattr(llm, 'get_llama_client', lambda c: SimpleNamespace(
        chat=SimpleNamespace(completions=FakeCompletions())))
    list(llm.chat_stream_events([{'role': 'user', 'content': 'hi'}]))
    llm._complete(messages=[{'role': 'user', 'content': 'hi'}], label='t')
    assert sent == ['qwen4-away', 'qwen4-away']
