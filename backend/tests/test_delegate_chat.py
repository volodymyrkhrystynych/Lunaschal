"""The Chat tab's decide-act-answer turn, and its SSE framing.

The model is faked at two seams: the shared gathering loop's tool turns and
`chat_stream_events` (the answer). What's under test is the glue between them —
what the tools stage, what crosses from the delegate into the answering prompt,
and what reaches the browser.

The `propose_*` tools run on *this* turn rather than inside the delegate: the
delegate is handed one `task` string with the conversation already paraphrased
out of it, so a deadline or an urgency mentioned in passing never survived the
hand-off.
"""
import json
import threading
import time
from types import SimpleNamespace

import pytest

from backend.delegate import chat as delegate_chat
from backend.delegate import research_tools


def _call(name='delegate', args=None, call_id='c1'):
    return SimpleNamespace(
        id=call_id,
        content=None,
        function=SimpleNamespace(
            name=name,
            arguments=json.dumps(args if args is not None else {'task': 'do the thing'}),
        ),
    )


@pytest.fixture
def answered(monkeypatch):
    """Stub the answering turn and hand back what prompt it was given."""
    seen = {}

    def fake_stream_events(messages):
        seen['messages'] = messages
        yield ('content', 'Sure thing.')

    monkeypatch.setattr(delegate_chat, 'chat_stream_events', fake_stream_events)
    return seen


def _decides(monkeypatch, calls):
    responses = [
        SimpleNamespace(content='', tool_calls=list(calls)),
        SimpleNamespace(content='', tool_calls=None),
    ]
    seen = {'count': 0}

    def fake_turn(messages, tools, max_tokens=None):
        i = min(seen['count'], len(responses) - 1)
        seen['count'] += 1
        response = responses[i]
        return response, 'tool_calls' if response.tool_calls else 'stop'

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', fake_turn)


def _no_tools(monkeypatch):
    _decides(monkeypatch, [])


def _main_script(monkeypatch, responses):
    seen = []

    def fake_turn(messages, tools, max_tokens=None):
        seen.append(list(messages))
        response = responses[min(len(seen) - 1, len(responses) - 1)]
        return response, 'tool_calls' if response.tool_calls else 'stop'

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', fake_turn)
    return seen


def _delegates(monkeypatch, result, task='do the thing'):
    _decides(monkeypatch, [_call('delegate', {
        'task': task, 'reason': 'current',
    })])
    monkeypatch.setattr(
        research_tools.agent, 'run', lambda t, **kw: result,
    )


def _drain(messages=None):
    return list(delegate_chat.stream_reply(messages or [{'role': 'user', 'content': 'hi'}]))


def test_an_ordinary_message_runs_no_tools_at_all(monkeypatch, answered):
    _no_tools(monkeypatch)
    events = _drain()

    assert [k for k, _ in events] == ['content', 'done']
    assert events[-1][1] == {'steps': [], 'sources': [], 'evidence': [], 'proposals': [],
                             'truncated': False, 'timedOut': False}


def test_unexecuted_todo_claim_does_not_become_answer_evidence(monkeypatch, answered, client):
    _main_script(monkeypatch, [
        SimpleNamespace(content="I've added milk and laundry.", tool_calls=None),
    ])
    _drain([{'role': 'user', 'content': 'Add milk and laundry to my todos'}])
    assert not any("I've added milk and laundry." in (m.get('content') or '')
                   for m in answered['messages'])
    assert 'To-dos saved in this turn: []' in answered['messages'][-1]['content']
    assert client.get('/api/tasks/chat-todos').get_json() == []


def test_todo_receipts_match_items_visible_through_the_api(monkeypatch, answered, client):
    _main_script(monkeypatch, [
        SimpleNamespace(content="I'll add three.", tool_calls=[
            _call('add_todos', {'items': [{'title': 'Milk'}, {'title': 'Laundry'}]}),
        ]),
        SimpleNamespace(content="Added milk, laundry and an invented third item.", tool_calls=None),
    ])
    events = _drain([{'role': 'user', 'content': 'Add milk and laundry'}])
    rows = client.get('/api/tasks/chat-todos').get_json()
    assert [row['title'] for row in rows] == ['Milk', 'Laundry']
    assert all(row['done'] is False for row in rows)
    assert events[-1][1]['steps'][0]['ok'] is True
    prompt = answered['messages']
    assert not any('invented third item' in (m.get('content') or '') for m in prompt)
    assert 'To-dos saved in this turn: ["Milk; Laundry"]' in prompt[-1]['content']
    assert any(m['role'] == 'tool' and 'already saved' in m['content'] for m in prompt)


def test_a_staged_unlock_card_is_named_in_the_answer_instruction(monkeypatch, answered):
    from backend.gaming import lock
    from backend.db.connection import get_db
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6]})
    _decides(monkeypatch, [_call('end_workday', {})])
    events = _drain([{'role': 'user', 'content': "I'm done with work"}])
    assert [p['kind'] for p in events[-1][1]['proposals']] == ['unlock_gaming']
    assert 'tap Unlock gaming' in answered['messages'][-1]['content']


def _reply_after_lock_message(client, monkeypatch, announce=True):
    from backend.gaming import enforcer, lock
    from backend.db.connection import get_db
    monkeypatch.setattr('backend.coach.deliver.push', lambda *a, **k: {'pushed': 0})
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6]})
    conv = client.post('/api/chat/conversations', json={}).get_json()['id']
    if announce:
        enforcer.announce(['steam'])
    client.post(f'/api/chat/conversations/{conv}/messages',
                json={'role': 'user', 'content': 'Yeah, go over it with me'})
    _no_tools(monkeypatch)
    return list(delegate_chat.stream_reply(
        [{'role': 'user', 'content': 'Yeah, go over it with me'}], conversation_id=conv))


def test_a_reply_to_the_lock_message_stages_the_card_even_when_the_model_skips_it(
        monkeypatch, answered, client):
    events = _reply_after_lock_message(client, monkeypatch)
    done = events[-1][1]
    assert [s['tool'] for s in done['steps']] == ['end_workday']
    assert [p['kind'] for p in done['proposals']] == ['unlock_gaming']
    assert 'tap Unlock gaming' in answered['messages'][-1]['content']


def test_an_ordinary_message_on_a_locked_day_stages_nothing(monkeypatch, answered, client):
    events = _reply_after_lock_message(client, monkeypatch, announce=False)
    assert events[-1][1]['proposals'] == []
    assert 'still locked' in answered['messages'][-1]['content']


def _lock_on():
    from backend.gaming import lock
    from backend.db.connection import get_db
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6]})


# The morning a production chat failed: the briefing and two coach messages,
# then the user's first message of the day.
COACH_RUN = [
    {'role': 'assistant', 'content': '**Yesterday ★★☆☆☆** — 4 of 16 done',
     'createdAt': '2026-11-21T09:27:47Z'},
    {'role': 'assistant', 'content': '**Daily learning note** — supports your goal',
     'createdAt': '2026-11-21T13:00:29Z'},
    {'role': 'assistant', 'content': '**15-Day Weigh-In Streak**', 'createdAt': '2026-11-21T14:00:33Z'},
]


def test_done_with_work_stages_the_card_when_the_model_skips_it(monkeypatch, answered):
    """The production failure: no lock announcement to reply to, a plain
    "i'm done with work", and a decision turn with no tool call — the reply
    then promised an unlocked game and no card ever appeared."""
    _lock_on()
    _no_tools(monkeypatch)
    events = _drain(COACH_RUN + [{'role': 'user', 'content': "i'm done with work",
                                  'createdAt': '2026-11-21T17:06:23Z'}])
    done = events[-1][1]
    assert [s['tool'] for s in done['steps']] == ['end_workday']
    assert [p['kind'] for p in done['proposals']] == ['unlock_gaming']
    assert 'tap Unlock gaming' in answered['messages'][-1]['content']


def test_saying_work_is_not_done_stages_nothing(monkeypatch, answered):
    _lock_on()
    _no_tools(monkeypatch)
    events = _drain([{'role': 'user', 'content': "I'm not done with work yet, what's left?"}])
    assert events[-1][1]['proposals'] == []
    assert 'still locked' in answered['messages'][-1]['content']


def test_done_with_work_on_an_unlocked_day_is_left_to_the_model(monkeypatch, answered):
    _no_tools(monkeypatch)  # the lock is off by default
    events = _drain([{'role': 'user', 'content': "i'm done with work"}])
    assert events[-1][1]['steps'] == []


def test_a_tool_name_written_as_text_runs_as_the_call(monkeypatch, answered):
    """What the decision turn actually returned, four runs in five: the call
    as prose, with the history's timestamp copied onto it. The message is not
    one the backstop matches, so the step can only have come from the repair."""
    _lock_on()
    seen = _main_script(monkeypatch, [
        SimpleNamespace(content='[today 12:06] end_workday', tool_calls=None),
        SimpleNamespace(content='', tool_calls=None),
    ])
    events = _drain([{'role': 'user', 'content': 'Yeah, go over it with me'}])
    assert [p['kind'] for p in events[-1][1]['proposals']] == ['unlock_gaming']
    assert len(seen) == 2  # the repaired call got a tool result and a follow-up turn
    assert seen[1][-2]['tool_calls'][0]['function']['name'] == 'end_workday'


def test_a_run_of_assistant_messages_reaches_the_model_as_one_turn(monkeypatch, answered):
    seen = _main_script(monkeypatch, [SimpleNamespace(content='', tool_calls=None)])
    _drain(COACH_RUN + [{'role': 'user', 'content': 'hi', 'createdAt': '2026-11-21T17:06:23Z'}])
    roles = [m['role'] for m in seen[0]]
    assert roles[:3] == ['system', 'assistant', 'user']
    merged = seen[0][1]['content']
    assert 'Yesterday' in merged and 'Daily learning note' in merged and 'Weigh-In' in merged
    assert merged.count('] ') == 3  # each part keeps its own time stamp


def test_no_unlock_note_without_a_card(monkeypatch, answered):
    _no_tools(monkeypatch)
    _drain()
    assert 'Unlock gaming' not in answered['messages'][-1]['content']


def test_refused_todos_are_not_reported_as_saved(monkeypatch, answered):
    _decides(monkeypatch, [_call('add_todos', {'items': []})])
    events = _drain()
    assert events[-1][1]['steps'][0]['ok'] is False
    assert 'To-dos saved in this turn: []' in answered['messages'][-1]['content']


def test_followup_sees_saved_todo_receipts_without_mutating_history(monkeypatch, answered):
    messages = [
        {'role': 'user', 'content': 'Add buy milk'},
        {'role': 'assistant', 'content': 'Done.', 'metadata': json.dumps({
            'steps': [{'tool': 'add_todos', 'ok': True, 'arg': 'Buy milk'},
                      {'tool': 'add_todos', 'ok': False, 'arg': 'Refused item'}],
        })},
        {'role': 'user', 'content': 'Also call the dentist'},
    ]
    seen = _main_script(monkeypatch, [SimpleNamespace(content='', tool_calls=None)])
    _drain(messages)
    receipt = next(m['content'] for m in seen[0] if m['role'] == 'assistant')
    assert 'Previously saved to-dos; do not add again: Buy milk' in receipt
    assert 'Refused item' not in receipt
    assert 'Act on the latest user message only' in seen[0][-1]['content']
    assert messages[1]['content'] == 'Done.'


@pytest.mark.parametrize('metadata', ['invalid json', '[]', {'steps': None}, None])
def test_saved_todo_receipts_tolerate_legacy_metadata(metadata):
    message = {'role': 'assistant', 'content': 'Hello', 'metadata': metadata}
    assert delegate_chat._with_saved_todos([message]) == [message]


def test_a_proposal_tool_runs_on_this_turn_and_stages_a_card(monkeypatch, answered):
    """It used to take a delegate round-trip to get here, and the detail the
    user gave had to survive being paraphrased into a task string on the way."""
    _decides(monkeypatch, [_call('propose_calendar_event', {
        'title': 'Book the flights', 'date': '2026-08-14',
    })])
    events = _drain()

    payload = events[-1][1]
    assert payload['proposals'][0]['kind'] == 'calendar'
    assert payload['proposals'][0]['data']['title'] == 'Book the flights'
    assert payload['steps'][0]['tool'] == 'propose_calendar_event'


def test_the_answering_turn_is_told_the_card_is_not_saved(monkeypatch, answered):
    """A reply that says "added that for you" over an unconfirmed card is worse
    than not offering at all."""
    _decides(monkeypatch, [_call('propose_calendar_event', {
        'title': 'Dentist appointment', 'date': '2026-08-14',
    })])
    _drain()

    tool_message = next(m for m in answered['messages'] if m['role'] == 'tool')
    assert 'Nothing has been saved yet' in tool_message['content']


def test_several_tool_calls_on_one_turn_all_run(monkeypatch, answered):
    """"add this to my calendar, and remind me about the Dave thing" is one
    card and one question. The old code kept the first delegate call and
    dropped the rest."""
    _decides(monkeypatch, [
        _call('propose_calendar_event',
              {'title': 'Dentist appointment', 'date': '2026-08-14'}, call_id='c1'),
        _call('ask_user', {'question': 'When is the Dave thing?'}, call_id='c2'),
    ])
    events = _drain()

    payload = events[-1][1]
    assert [s['tool'] for s in payload['steps']] == ['propose_calendar_event', 'ask_user']
    # Asking never cancels an unrelated card, and never adds one of its own.
    assert len(payload['proposals']) == 1
    assert payload['proposals'][0]['data']['title'] == 'Dentist appointment'
    assert len([m for m in answered['messages'] if m['role'] == 'tool']) == 2


def test_asking_for_clarification_stages_nothing(monkeypatch, answered):
    """The whole reason to ask is that there is no honest payload yet, so a
    turn that only asks must leave no card behind."""
    _decides(monkeypatch, [_call('ask_user', {'question': 'This Friday or next?'})])
    events = _drain()

    payload = events[-1][1]
    assert payload['proposals'] == []
    assert payload['steps'][0]['tool'] == 'ask_user'
    tool_message = next(m for m in answered['messages'] if m['role'] == 'tool')
    assert 'This Friday or next?' in tool_message['content']


def test_only_the_summary_crosses_into_the_answering_prompt(monkeypatch, answered):
    """The compression *is* the point of delegating: the main chat's context
    must not grow by the delegate's whole transcript."""
    _delegates(monkeypatch, {
        'steps': [{'tool': 'web_search', 'ok': True}],
        'sources': [],
        'summary': 'FSRS 5 was released in July 2024.',
        'truncated': False,
    })
    _drain()

    tool_messages = [m for m in answered['messages'] if m['role'] == 'tool']
    assert len(tool_messages) == 1
    assert tool_messages[0]['content'] == 'FSRS 5 was released in July 2024.'


def test_local_search_and_read_stay_on_the_main_agents_transcript(
        monkeypatch, answered):
    """The final-answering model sees the actual local results and passage,
    rather than receiving another model's summary of them."""
    _main_script(monkeypatch, [
        SimpleNamespace(content='', tool_calls=[_call(
            'local_knowledge_search', {'queries': [
                'Charlie and the Chocolate Factory',
                'Charlie and the Chocolate Factory book',
            ]},
        )]),
        SimpleNamespace(content='', tool_calls=[_call(
            'local_knowledge_read', {'archiveId': 'wiki', 'path': 'Charlie'},
        )]),
        SimpleNamespace(content='', tool_calls=None),
    ])

    def local(name, args):
        if name == 'local_knowledge_search':
            return ('Charlie — archiveId=wiki path=Charlie', {
                'tool': name, 'arg': args['queries'][0],
                'queries': args['queries'], 'ok': True, 'count': 1,
            })
        return ('# Charlie and the Chocolate Factory\nFirst published in 1964.', {
            'tool': name, 'arg': 'Charlie and the Chocolate Factory', 'ok': True,
            'sources': [{'url': '/api/knowledge/wiki/Charlie', 'title': 'Charlie'}],
            'evidence': {'kind': 'offline_knowledge', 'title': 'Charlie',
                         'excerpt': 'First published in 1964.'},
        })

    monkeypatch.setattr(research_tools.knowledge_tools, 'run_tool', local)
    monkeypatch.setattr(research_tools.agent, 'run',
                        lambda *_a, **_k: pytest.fail('web delegate was not needed'))

    payload = _drain()[-1][1]

    assert [s['tool'] for s in payload['steps']] == [
        'local_knowledge_search', 'local_knowledge_read',
    ]
    assert payload['evidence'][0]['excerpt'] == 'First published in 1964.'
    tool_text = '\n'.join(
        m['content'] for m in answered['messages'] if m['role'] == 'tool'
    )
    assert 'First published in 1964' in tool_text


def test_web_delegate_requires_local_attempt_unless_question_is_current(
        monkeypatch, answered):
    _main_script(monkeypatch, [
        SimpleNamespace(content='', tool_calls=[_call(
            'delegate', {'task': 'look it up', 'reason': 'local_insufficient'},
        )]),
        SimpleNamespace(content='', tool_calls=None),
    ])
    monkeypatch.setattr(research_tools.agent, 'run',
                        lambda *_a, **_k: pytest.fail('delegate should be gated'))

    payload = _drain()[-1][1]

    assert payload['steps'][0]['error'] == 'the offline library was not searched first'


def test_web_delegate_requires_reading_a_local_hit(monkeypatch, answered):
    _main_script(monkeypatch, [
        SimpleNamespace(content='', tool_calls=[_call(
            'local_knowledge_search', {'queries': ['the novel', 'novel title']},
        )]),
        SimpleNamespace(content='', tool_calls=[_call(
            'delegate', {'task': 'the novel', 'reason': 'local_insufficient'},
        )]),
        SimpleNamespace(content='', tool_calls=None),
    ])
    monkeypatch.setattr(research_tools.knowledge_tools, 'run_tool', lambda name, args: (
        'one result', {'tool': name, 'ok': True, 'count': 1},
    ))
    monkeypatch.setattr(research_tools.agent, 'run',
                        lambda *_a, **_k: pytest.fail('local hit was not read'))

    payload = _drain()[-1][1]

    assert payload['steps'][-1]['error'] == 'none of the offline results were read first'


def test_an_inherently_current_question_can_go_directly_to_web(
        monkeypatch, answered):
    _main_script(monkeypatch, [
        SimpleNamespace(content='', tool_calls=[_call(
            'delegate', {'task': 'weather today', 'reason': 'current'},
        )]),
        SimpleNamespace(content='', tool_calls=None),
    ])
    monkeypatch.setattr(research_tools.agent, 'run', lambda *_a, **_k: {
        'summary': 'Rain today.',
        'sources': [{'url': 'https://weather.example', 'title': 'Weather'}],
        'steps': [{'tool': 'web_search', 'ok': True}],
    })

    payload = _drain()[-1][1]

    assert payload['steps'][0]['tool'] == 'delegate'
    assert payload['sources'][0]['title'] == 'Weather'


def test_the_transcript_keeps_a_well_formed_tool_exchange(monkeypatch, answered):
    """A tool result with no preceding assistant tool_call is a malformed
    history that llama-server's template renders wrong."""
    _delegates(monkeypatch, {'steps': [], 'sources': [],
                             'summary': 'done', 'truncated': False})
    _drain()

    roles = [m['role'] for m in answered['messages']]
    assert roles.index('assistant') < roles.index('tool')
    assistant = next(m for m in answered['messages'] if m['role'] == 'assistant')
    assert assistant['tool_calls'][0]['function']['name'] == 'delegate'


def test_proposals_and_steps_ride_the_done_event(monkeypatch, answered):
    """The browser persists these onto the message metadata and turns proposals
    into confirm cards — a reload has to redraw the same trace, and the live
    events are gone by then."""
    _decides(monkeypatch, [_call('propose_calorie_log',
                                 {'description': 'burger', 'calories': 650})])
    events = _drain()

    kind, payload = events[-1]
    assert kind == 'done'
    assert payload['proposals'] == [
        {'kind': 'calorie', 'data': {'description': 'burger', 'calories': 650}}
    ]
    # The step streamed live *and* rides the done event.
    assert ('step', payload['steps'][0]) in events
    assert len(payload['steps']) == 1


def test_a_delegate_run_contributes_its_sources(monkeypatch, answered):
    _delegates(monkeypatch, {
        'steps': [{'tool': 'web_search', 'ok': True}],
        'sources': [{'url': 'https://example.com', 'title': 'Example'}],
        'summary': 'Found it.',
        'truncated': False,
    })
    payload = _drain()[-1][1]
    assert payload['sources'] == [{'url': 'https://example.com', 'title': 'Example'}]


def test_a_failed_decision_turn_still_produces_a_reply(monkeypatch, answered):
    """The classifier's sin was swallowing failure into a fake result with no
    reply and no error. Losing the delegate must cost the delegate only."""
    def boom(messages, tools, max_tokens=None):
        raise RuntimeError('llama-server is down')

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', boom)
    events = _drain()

    assert [k for k, _ in events] == ['content', 'done']


def test_the_decision_turn_is_capped_and_offers_the_whole_toolbox(monkeypatch, answered):
    """Uncapped, a model that decided *not* to act writes a whole reply we are
    about to throw away — dead air before the real answer starts."""
    seen = {}

    def fake_turn(messages, tools, max_tokens=None):
        seen['max_tokens'] = max_tokens
        seen['tools'] = tools
        return SimpleNamespace(content='', tool_calls=None), 'stop'

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', fake_turn)
    _drain()

    assert seen['max_tokens'] == delegate_chat.tool_loop.TURN_MAX_TOKENS
    offered = {t['function']['name'] for t in seen['tools']}
    assert offered == {'local_knowledge_search', 'local_knowledge_read',
                       'delegate', 'add_todos', 'propose_calendar_event',
                       'propose_screenshot_titles',
                       'propose_calorie_log', 'propose_food_log', 'propose_recipe',
                       'draft_flashcard', 'propose_flashcards',
                       'create_note_to_self', 'ask_user', 'remember',
                       'search_conversations', 'search_journal', 'read_day',
                       'find_untitled_screenshots', 'wiki_read', 'wiki_search', 'create_goal', 'list_goals',
                       'set_overarching_goal', 'edit_goal',
                       'check_goal', 'update_goal', 'record_excuse', 'get_day_review',
                       'adjust_day_rating', 'set_habit_cue', 'end_workday', 'set_gaming_skip_allowance',
                       'list_emails', 'read_email'}


def test_the_research_toolset_is_research_and_nothing_else(monkeypatch, answered):
    """The Writing discussion gets the library and the delegate. It has no
    confirm cards to stage a proposal onto, and the life wiki is about the user
    rather than the piece they are writing."""
    seen = {}

    def fake_turn(messages, tools, max_tokens=None):
        seen['tools'] = tools
        seen['note'] = messages[-1]['content']
        return SimpleNamespace(content='', tool_calls=None), 'stop'

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', fake_turn)
    list(delegate_chat.stream_reply(
        [{'role': 'user', 'content': 'hi'}], 'YOU HELP ME WRITE',
        toolset='research',
    ))

    offered = {t['function']['name'] for t in seen['tools']}
    assert offered == {'local_knowledge_search', 'local_knowledge_read', 'delegate'}
    assert seen['note'] == delegate_chat.RESEARCH_TURN_NOTE


def test_the_research_turn_carries_the_same_offline_first_rule():
    """One copy of the wording, or the three surfaces drift apart again — which
    is how the Ideas discussion ended up with no offline-first rule at all."""
    from backend.delegate import research_tools

    assert research_tools.RESEARCH_NOTE in delegate_chat.RESEARCH_TURN_NOTE
    assert research_tools.RESEARCH_NOTE in delegate_chat.DECISION_NOTE
    # And the Chat tab's own paragraphs are still only on the Chat tab's turn.
    assert 'propose_' in delegate_chat.DECISION_NOTE
    assert 'propose_' not in delegate_chat.RESEARCH_TURN_NOTE
    assert 'remember' not in delegate_chat.RESEARCH_TURN_NOTE


def test_a_tool_call_the_model_invented_is_ignored(monkeypatch, answered):
    """Dispatching an unknown name would answer "Unknown tool" into the
    transcript, which reads to the model as a broken tool rather than one that
    never existed."""
    def fake_turn(messages, tools, max_tokens=None):
        return SimpleNamespace(
            content='', tool_calls=[_call('propose_mortgage', {'x': 1})],
        ), 'tool_calls'

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', fake_turn)
    events = _drain()

    assert events[-1][1]['steps'] == []
    assert not any(m['role'] == 'tool' for m in answered['messages'])


def test_thinking_and_content_stay_separate_channels(monkeypatch):
    """Reasoning rendered into the reply is the failure the split exists to
    prevent."""
    _no_tools(monkeypatch)
    monkeypatch.setattr(
        delegate_chat, 'chat_stream_events',
        lambda messages: iter([('thinking', 'hmm'), ('content', 'Hello.')]),
    )
    events = _drain()
    assert [k for k, _ in events] == ['thinking', 'content', 'done']


def test_a_truncated_answer_is_reported_on_done_not_as_a_delta(monkeypatch):
    """A turn that spent its whole output budget inside <think> answers with
    nothing, and looks exactly like a model that had nothing to say. The flag
    rides on `done` — it isn't known until the stream ends, and it is a fact
    about the reply, which is what gets persisted."""
    _no_tools(monkeypatch)
    monkeypatch.setattr(
        delegate_chat, 'chat_stream_events',
        lambda messages: iter([('thinking', 'round in circles'),
                               ('truncated', True)]),
    )
    events = _drain()

    assert [k for k, _ in events] == ['thinking', 'done']
    assert events[-1][1]['truncated'] is True


def test_tools_disabled_skips_the_decision_turn(monkeypatch, answered):
    """The voice listener and nudges speak their replies aloud, where a staged
    card is invisible and the decision turn is pure added latency."""
    def boom(*args, **kwargs):
        raise AssertionError('the decision turn must not run')

    monkeypatch.setattr(delegate_chat.tool_loop, 'chat_tool_turn', boom)
    events = list(delegate_chat.stream_reply(
        [{'role': 'user', 'content': 'hi'}], 'CUSTOM PROMPT', toolset='none'
    ))
    assert [k for k, _ in events] == ['content', 'done']


# --- SSE framing on the route ---

def _post(client, body):
    resp = client.post('/api/chat/stream', data=json.dumps(body),
                       content_type='application/json')
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _events(payload: str) -> list[dict]:
    return [json.loads(line[6:]) for line in payload.splitlines()
            if line.startswith('data: ') and line[6:] != '[DONE]']


def test_the_route_frames_every_event_kind(client, monkeypatch):
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr(
        'backend.routes.chat.delegate_chat.stream_reply',
        lambda messages, system_prompt, toolset='chat', **_kw: iter([
            ('step', {'tool': 'web_search', 'ok': True, 'count': 3}),
            ('thinking', 'weighing it up'),
            ('content', 'Here you go.'),
            ('done', {'steps': [], 'sources': [], 'proposals': []}),
        ]),
    )
    body = _post(client, {'messages': [{'role': 'user', 'content': 'hi'}]})

    events = _events(body)
    # A step event goes out bare, keyed by `tool` — the shape the browser
    # already keys on, and what old websearch-mode messages persisted.
    assert events[0]['tool'] == 'web_search'
    assert events[1] == {'thinking': 'weighing it up'}
    assert events[2] == {'content': 'Here you go.'}
    assert events[3]['done'] is True
    assert body.rstrip().endswith('data: [DONE]')


def test_a_mid_stream_failure_reaches_the_browser(client, monkeypatch):
    """The bug this whole change came from was a request that produced no
    reply, no error and no log line."""
    def exploding(messages, system_prompt, toolset='chat', **_kw):
        yield ('content', 'partial')
        raise RuntimeError('llama-server died')

    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr('backend.routes.chat.delegate_chat.stream_reply', exploding)

    events = _events(_post(client, {'messages': []}))
    assert events[-1]['error'] == 'llama-server died'


def test_the_lane_slot_is_released_after_the_turn(client, monkeypatch):
    """Held across the delegate sub-loop *and* the streamed answer, then
    released — a leaked mark defers background work for a whole MARK_TTL."""
    from backend.ai import service

    service.reset()
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr(
        'backend.routes.chat.delegate_chat.stream_reply',
        lambda messages, system_prompt, toolset='chat', **_kw: iter([('content', 'hi')]),
    )
    _post(client, {'messages': []})
    assert service.interactive_active() is False


def _new_conversation(db):
    import time
    conv_id = 'conv1'
    now = int(time.time())
    db.execute(
        'INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?,?,?,?)',
        (conv_id, None, now, now),
    )
    db.commit()
    return conv_id


def test_a_conversation_id_persists_the_reply_via_a_background_run(client, monkeypatch):
    """The reply generates on a thread independent of this request — this
    test drives the SSE route end-to-end (a real thread, a real DB row) and
    checks the *row*, not just the framed events, since the row is what a
    disconnected client recovers from."""
    from backend.db.connection import get_db, row_to_dict

    db = get_db()
    conv_id = _new_conversation(db)
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr(
        'backend.routes.chat.delegate_chat.stream_reply',
        lambda messages, system_prompt, toolset='chat', **_kw: iter([
            ('content', 'Here you go.'),
            ('done', {'steps': [{'tool': 'web_search', 'ok': True}],
                      'sources': [{'url': 'https://ex.com'}], 'proposals': []}),
        ]),
    )

    body = _post(client, {
        'messages': [{'role': 'user', 'content': 'hi'}],
        'conversationId': conv_id,
    })

    events = _events(body)
    assert 'messageId' in events[0]
    message_id = events[0]['messageId']
    assert any(e.get('content') == 'Here you go.' for e in events)

    row = row_to_dict(db.execute('SELECT * FROM messages WHERE id=?', (message_id,)).fetchone())
    assert row['status'] == 'done'
    assert row['content'] == 'Here you go.'
    assert row['role'] == 'assistant'
    assert row['conversationId'] == conv_id
    metadata = json.loads(row['metadata'])
    assert metadata['steps'] == [{'tool': 'web_search', 'ok': True}]
    # Stamped when generation stopped, not when the row was made. Without it a
    # question and its answer both carry the moment the request started.
    assert row['finishedAt'] is not None
    assert row['finishedAt'] >= row['createdAt']


def test_a_conversation_id_run_that_fails_leaves_an_error_row(client, monkeypatch):
    from backend.db.connection import get_db, row_to_dict

    db = get_db()
    conv_id = _new_conversation(db)
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)

    def exploding(messages, system_prompt, toolset='chat', **_kw):
        yield ('content', 'partial')
        raise RuntimeError('llama-server died')

    monkeypatch.setattr('backend.routes.chat.delegate_chat.stream_reply', exploding)

    body = _post(client, {'messages': [], 'conversationId': conv_id})
    events = _events(body)
    message_id = events[0]['messageId']
    assert events[-1]['error'] == 'llama-server died'

    row = row_to_dict(db.execute('SELECT * FROM messages WHERE id=?', (message_id,)).fetchone())
    assert row['status'] == 'error'
    assert row['error'] == 'llama-server died'
    assert row['content'] == 'partial'
    # A run that died still stopped at a knowable moment, and the partial text
    # it left is worth timestamping.
    assert row['finishedAt'] is not None


def test_no_conversation_id_keeps_the_inline_legacy_path(client, monkeypatch):
    """Voice/morning-checkin/Writing discussions never pass a conversationId —
    they must keep getting the original inline generator, with no message row
    created anywhere."""
    from backend.db.connection import get_db

    db = get_db()
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr(
        'backend.routes.chat.delegate_chat.stream_reply',
        lambda messages, system_prompt, toolset='chat', **_kw: iter([('content', 'hi')]),
    )

    _post(client, {'messages': [], 'systemPrompt': 'You are a nudge.'})

    assert db.execute('SELECT COUNT(*) AS n FROM messages').fetchone()['n'] == 0


def test_a_caller_supplied_prompt_turns_the_tools_off(client, monkeypatch):
    """The voice listener, nudges and the morning check-in speak their replies
    aloud — there is no card to confirm a proposal on and nowhere to read a
    clarifying question, so the whole decision turn is pure added latency."""
    seen = {}

    def fake(messages, system_prompt, toolset='chat', **_kw):
        seen['toolset'] = toolset
        yield ('content', 'ok')

    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr('backend.routes.chat.delegate_chat.stream_reply', fake)

    _post(client, {'messages': [], 'systemPrompt': 'You are a nudge.'})
    assert seen['toolset'] == 'none'

    _post(client, {'messages': []})
    assert seen['toolset'] == 'chat'


def test_a_screen_can_ask_for_the_research_tools_by_name(client, monkeypatch):
    """The Writing discussion posts its own prompt like the voice listener does,
    but it *is* a screen: it can show a step and read a clarifying question, so
    it opts back in to the research half — and only that half."""
    seen = {}

    def fake(messages, system_prompt, toolset='chat', **_kw):
        seen['toolset'] = toolset
        yield ('content', 'ok')

    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr('backend.routes.chat.delegate_chat.stream_reply', fake)

    _post(client, {'messages': [], 'systemPrompt': 'You help me write.',
                   'toolset': 'research'})
    assert seen['toolset'] == 'research'


def test_an_unrecognised_toolset_falls_back_instead_of_failing(client, monkeypatch):
    """The error path here is a `data:` frame after a 200 has already gone out,
    so a typo in a client should cost the tools, not the reply."""
    seen = {}

    def fake(messages, system_prompt, toolset='chat', **_kw):
        seen['toolset'] = toolset
        yield ('content', 'ok')

    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr('backend.routes.chat.delegate_chat.stream_reply', fake)

    _post(client, {'messages': [], 'toolset': 'wat'})
    assert seen['toolset'] == 'chat'

    _post(client, {'messages': [], 'systemPrompt': 'nudge', 'toolset': 'wat'})
    assert seen['toolset'] == 'none'


def test_an_attached_photos_reading_reaches_the_answering_prompt(client, monkeypatch, answered):
    """The photo has to become text *before* `stamp_messages` runs — that helper
    rebuilds each message as `[today 21:58] <content>`, so anything not already
    in `content` by then never reaches the model at all."""
    _no_tools(monkeypatch)
    db = client.application  # noqa: F841 - the fixture is what gives us a DB
    from backend.db.connection import get_db

    conn = get_db()
    conn.execute("INSERT INTO conversations(id, day_key, mode, created_at, updated_at)"
                 " VALUES ('c1','2026-08-09','chat',0,0)")
    conn.execute(
        "INSERT INTO chat_attachments(id, conversation_id, path, description,"
        " description_status, position, created_at)"
        " VALUES ('a1','c1','/tmp/x.jpg','A plate of vareniki.','done',0,0)"
    )
    conn.commit()

    _drain([{'role': 'user', 'content': 'what is this',
             'createdAt': '2026-08-09T12:00:00', 'attachmentIds': ['a1']}])

    user_turn = next(m for m in answered['messages'] if m['role'] == 'user')
    assert 'A plate of vareniki.' in user_turn['content']
    # Still stamped, so the two features compose rather than one clobbering the other.
    assert user_turn['content'].startswith('[')


# --- The chat deadline ----------------------------------------------------
#
# Established here rather than by the caller, so every caller gets it: the
# voice listener waiting on a spoken reply has more reason to want one than the
# Chat tab does, not less.


def test_a_reply_that_runs_past_its_budget_keeps_what_streamed(client, monkeypatch):
    """No salvage rewrite, unlike the research tools: this text is already the
    answer and the user has been reading it arrive. Regenerating it would
    replace what they have with something they must re-read."""
    _no_tools(monkeypatch)

    def endless(messages):
        yield ('content', 'The first part is fine. ')
        yield ('content', 'and this arrived after the buzzer')
        yield ('content', 'this never should')

    monkeypatch.setattr(delegate_chat, 'chat_stream_events', endless)
    monkeypatch.setattr(delegate_chat.limits, 'chat_deadline', lambda: 100)
    # One deadline check belongs to the main tool-selection turn before answer
    # streaming begins; the next two are after the first and second deltas.
    clock = iter([50, 50, 999, 999])
    monkeypatch.setattr(delegate_chat.time, 'monotonic', lambda: next(clock))

    events = list(delegate_chat.stream_reply([{'role': 'user', 'content': 'hi'}]))

    text = ''.join(p for k, p in events if k == 'content')
    assert text == 'The first part is fine. and this arrived after the buzzer'
    assert 'never should' not in text
    assert events[-1][1]['timedOut'] is True


def test_the_delegate_is_handed_the_replys_deadline(client, monkeypatch):
    """The outer bound its own budget and its nested deep pass are both clamped
    to — without it the chat timeout is decorative."""
    seen = {}
    _decides(monkeypatch, [_call('delegate', {
        'task': 'look it up', 'reason': 'current',
    })])

    def fake_run(task, **kwargs):
        seen['deadline'] = kwargs.get('deadline')
        return {'steps': [], 'sources': [], 'summary': 'found it'}

    monkeypatch.setattr(research_tools.agent, 'run', fake_run)
    monkeypatch.setattr(delegate_chat, 'chat_stream_events',
                        lambda messages: iter([('content', 'ok')]))
    deadline = time.monotonic() + 60
    monkeypatch.setattr(delegate_chat.limits, 'chat_deadline', lambda: deadline)

    list(delegate_chat.stream_reply([{'role': 'user', 'content': 'hi'}]))
    assert seen['deadline'] == deadline


def test_with_the_timeout_off_nothing_is_cut_short(client, monkeypatch):
    _no_tools(monkeypatch)
    monkeypatch.setattr(delegate_chat, 'chat_stream_events',
                        lambda messages: iter([('content', 'a'), ('content', 'b')]))
    monkeypatch.setattr(delegate_chat.limits, 'chat_deadline', lambda: None)

    events = list(delegate_chat.stream_reply([{'role': 'user', 'content': 'hi'}]))
    assert ''.join(p for k, p in events if k == 'content') == 'ab'
    assert events[-1][1]['timedOut'] is False


# --- SSE framing on the persisted (conversationId) path ---

def _conversation(db, conv_id='conv-sse'):
    import time as _time
    now = int(_time.time())
    db.execute(
        'INSERT INTO conversations(id, title, created_at, updated_at) VALUES (?,?,?,?)',
        (conv_id, None, now, now),
    )
    db.commit()
    return conv_id


def test_the_persisted_path_announces_the_row_before_anything_else(client, monkeypatch):
    """The first frame names the row the run is writing into. The browser keeps
    the reply it streamed on screen until *that* row comes back carrying it, so
    a missing frame is a reply rendered nowhere for the length of a refetch."""
    from backend.db.connection import get_db

    conv_id = _conversation(get_db())
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)
    monkeypatch.setattr(
        'backend.routes.chat.runs.delegate_chat.stream_reply',
        lambda messages, system_prompt, toolset='chat', **_kw: iter([
            ('content', 'Here you go.'),
            ('done', {'steps': [], 'sources': [], 'proposals': []}),
        ]),
    )

    body = _post(client, {'messages': [{'role': 'user', 'content': 'hi'}],
                          'conversationId': conv_id})
    events = _events(body)

    message_id = events[0]['messageId']
    assert message_id
    assert events[1] == {'content': 'Here you go.'}
    assert events[2]['done'] is True
    assert body.rstrip().endswith('data: [DONE]')

    row = get_db().execute('SELECT * FROM messages WHERE id=?', (message_id,)).fetchone()
    assert (row['status'], row['content']) == ('done', 'Here you go.')


def test_a_client_that_stops_reading_does_not_stop_the_run(client, monkeypatch, caplog):
    """Closing the response mid-reply is what a dropped connection looks like
    from here — and it must cost the connection, not the reply. The browser
    recovers by polling the row, so the row has to finish."""
    from backend.db.connection import get_db
    from backend.delegate import runs

    conv_id = _conversation(get_db(), 'conv-drop')
    release = threading.Event()
    monkeypatch.setattr('backend.routes.chat.is_ai_configured', lambda: True)

    def slow_stream_reply(messages, system_prompt, toolset='chat', **_kwargs):
        yield ('content', 'half a ')
        release.wait(timeout=5)
        yield ('content', 'sentence.')
        yield ('done', {'steps': [], 'sources': [], 'proposals': []})

    monkeypatch.setattr('backend.routes.chat.runs.delegate_chat.stream_reply',
                        slow_stream_reply)

    resp = client.post('/api/chat/stream',
                       data=json.dumps({'messages': [{'role': 'user', 'content': 'hi'}],
                                        'conversationId': conv_id}),
                       content_type='application/json')
    frames = iter(resp.response)
    message_id = json.loads(next(frames)[6:].decode().strip())['messageId']
    assert json.loads(next(frames)[6:].decode().strip()) == {'content': 'half a '}
    # Walk away mid-reply, exactly as a browser losing the connection does.
    resp.close()
    release.set()

    assert runs.wait_idle(timeout=5)
    row = get_db().execute('SELECT * FROM messages WHERE id=?', (message_id,)).fetchone()
    assert (row['status'], row['content']) == ('done', 'half a sentence.')
    # …and it says so. A reply that arrives whole after a pause is either a
    # slow one or a recovered one, and the two are indistinguishable from
    # either end without this line.
    assert any('disconnected mid-reply' in r.message for r in caplog.records)
