"""What each `llm_jobs.kind` actually runs.

One module listing every kind of background model work, so a job row can be
executed by a process that knows nothing about the request that created it.
That is the whole reason this file exists: a closure cannot be written to
SQLite, so the queue stores a name and arguments, and the mapping from name
back to code lives here.

Every handler takes `(target_id, payload)` and delegates to the function that
already owned the work — none of the feature logic moved. Those functions grew
a `now=True` branch instead: called normally they queue, called by the worker
they do the thing. Keeping both halves in one function is deliberate, because
the alternative is a pair that can drift, and the failure mode of drift here is
silent (work queued under a name whose handler does something subtly else).

Imports are inside the handlers. These modules are Flask blueprints that import
half the app, and importing them at module scope would make the job queue a
participant in the app's import graph rather than a leaf of it.
"""
from backend.ai import jobs


@jobs.handler('photo.orient')
def _photo_orient(target_id, payload):
    from backend.photo_orientation import orient

    orient(payload['table'], target_id)


@jobs.handler('journal.polish')
def _journal_polish(target_id, payload):
    from backend.routes.journal import _polish_bg
    _polish_bg(target_id, payload['raw_content'], now=True)


@jobs.handler('journal.metadata')
def _journal_metadata(target_id, payload):
    from backend.routes.journal import _generate_metadata_bg
    from backend.ai import service
    _generate_metadata_bg(target_id, payload['content'], now=True)
    # The entry has settled — titled, and still a journal entry after
    # autofile — so it can be read for things the user said they need to do.
    # Not when this run was deferred: it will be back, and queue it then.
    if service.deferred_reason() is None:
        jobs.enqueue('journal.extract_todos', target_id)
    from backend.journal import photo_events
    photo_events.enqueue(target_id)


@jobs.handler('journal.extract_todos')
def _journal_extract_todos(target_id, payload):
    from backend.journal.todos import offer_todos_from_entry
    offer_todos_from_entry(target_id)


@jobs.handler('journal.autofile')
def _journal_autofile(target_id, payload):
    from backend.routes.journal import autofile_entry
    autofile_entry(target_id)
    from backend.journal import photo_events
    photo_events.enqueue(target_id)


@jobs.handler('journal.photo_events')
def _journal_photo_events(target_id, payload):
    from backend.journal.photo_events import sync_entry
    sync_entry(target_id)


@jobs.handler('journal.transcribe_attachment')
def _journal_transcribe(target_id, payload):
    from backend.photo_orientation import await_verdict
    from backend.routes.journal import _transcribe_attachment_bg
    await_verdict(target_id)
    _transcribe_attachment_bg(
        target_id, payload['entry_id'], payload['kind'], payload['path'],
        payload['name'], into_entry=payload.get('into_entry', False), now=True,
    )


@jobs.handler('journal.summarize_youtube')
def _journal_summarize_youtube(target_id, payload):
    from backend.routes.journal import _summarize_youtube_bg

    _summarize_youtube_bg(
        target_id, payload['entry_id'], payload.get('title', ''), now=True
    )


@jobs.handler('journal.describe_audio')
def _journal_describe_audio(target_id, payload):
    from backend.routes.journal import _describe_attachment_bg
    _describe_attachment_bg(target_id, payload['entry_id'], payload['path'],
                            payload['name'], now=True)


@jobs.handler('chat.read_attachment')
def _chat_read_attachment(target_id, payload):
    from backend.routes.chat import _read_attachment_bg
    _read_attachment_bg(target_id, payload['path'], now=True)


@jobs.handler('chat.transcribe_recording')
def _chat_transcribe_recording(target_id, payload):
    from backend.routes.chat import _transcribe_recording_bg
    _transcribe_recording_bg(target_id, payload['message_id'], payload['path'], now=True)


@jobs.handler('todo.transcribe_recording')
def _todo_transcribe_recording(target_id, payload):
    from backend.routes.tasks import _transcribe_recording_bg
    _transcribe_recording_bg(target_id, now=True)


@jobs.handler('todo.refine_spoken')
def _todo_refine_spoken(target_id, payload):
    from backend.routes.tasks import refine_spoken_todo
    refine_spoken_todo(target_id, payload)


@jobs.handler('todo.assess')
def _todo_assess(target_id, payload):
    from backend.ai.todo_assessment import assess
    assess(target_id)


@jobs.handler('todo.from_entry')
def _todo_from_entry(target_id, payload):
    from backend.routes.tasks import todo_from_entry
    todo_from_entry(target_id)


@jobs.handler('chat.compaction')
def _chat_compaction(target_id, payload):
    from backend.chat.compaction import run_pending
    run_pending(target_id)


@jobs.handler('food.structure')
def _food_structure(target_id, payload):
    from backend.routes.food import structure_food_entry
    structure_food_entry(target_id, payload['text'])


@jobs.handler('food.transcribe_media')
def _food_transcribe_media(target_id, payload):
    from backend.routes.food import _transcribe_media_bg
    _transcribe_media_bg(target_id, payload['entry_id'], payload['path'], now=True)


@jobs.handler('food.describe_media')
def _food_describe_media(target_id, payload):
    from backend.photo_orientation import await_verdict
    from backend.routes.food import describe_food_media
    await_verdict(target_id)
    describe_food_media(target_id)


@jobs.handler('spending.structure')
def _spending_structure(target_id, payload):
    from backend.routes.spending import structure_spending_entry
    structure_spending_entry(target_id)


@jobs.handler('spending.transcribe_media')
def _spending_transcribe_media(target_id, payload):
    from backend.routes.spending import transcribe_spending_media
    transcribe_spending_media(target_id)


@jobs.handler('spending.describe_media')
def _spending_describe_media(target_id, payload):
    from backend.photo_orientation import await_verdict
    from backend.routes.spending import describe_spending_media
    await_verdict(target_id)
    describe_spending_media(target_id)


@jobs.handler('food.recipe_match')
def _food_recipe_match(target_id, payload):
    from backend.food.recipe_match import check_homemade_recipe_match
    check_homemade_recipe_match(target_id)


@jobs.handler('lifestyle.structure_workout')
def _lifestyle_structure_workout(target_id, payload):
    from backend.routes.lifestyle import structure_workout
    structure_workout(target_id, payload['text'])


@jobs.handler('learning.grade_attempt')
def _learning_grade_attempt(target_id, payload):
    from backend.routes.learning import _queue_grade
    _queue_grade(target_id, now=True)


@jobs.handler('learning.process_lesson')
def _learning_process_lesson(target_id, payload):
    from backend.learning.lessons import process_lesson
    process_lesson(target_id, force=bool(payload.get('force')))


@jobs.handler('calendar.classify')
def _calendar_classify(target_id, payload):
    from backend.ai.calendar import classify_event_categories
    classify_event_categories(target_id)


@jobs.handler('calendar.transcribe_recording')
def _calendar_transcribe_recording(target_id, payload):
    from backend.routes.calendar import _transcribe_recording_bg
    _transcribe_recording_bg(target_id, payload['event_id'], payload['path'], now=True)


@jobs.handler('calendar.title')
def _calendar_title(target_id, payload):
    from backend.ai.calendar import fill_event_title
    fill_event_title(target_id)


@jobs.handler('ideas.enrich')
def _ideas_enrich(target_id, payload):
    from backend.routes.ideas import _enrich_idea_bg
    _enrich_idea_bg(target_id, payload['raw_content'],
                    polish=payload.get('polish', True), now=True)


@jobs.handler('email.classify')
def _email_classify(target_id, payload):
    from backend.ai.email import classify_email
    classify_email(target_id)


@jobs.handler('email.brief')
def _email_brief(target_id, payload):
    from backend.email.brief import run
    run()


@jobs.handler('github_prs.summarize')
def _github_prs_summarize(target_id, payload):
    from backend.github_prs.sync import summarize
    summarize(target_id, payload['repo'], payload['number'])
