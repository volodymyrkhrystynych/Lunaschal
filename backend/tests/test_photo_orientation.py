import io

import pytest
from PIL import Image

from backend import photo_orientation
from backend.ai import orientation
from backend.db.connection import get_db

RED, GREEN, BLUE, WHITE = (255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255)


def upright() -> Image.Image:
    """Red top-left, green top-right, blue bottom-left: no rotation looks alike."""
    image = Image.new('RGB', (64, 64), WHITE)
    image.paste(RED, (0, 0, 32, 32))
    image.paste(GREEN, (32, 0, 64, 32))
    image.paste(BLUE, (0, 32, 32, 64))
    return image


def quadrant_error(a, b) -> int:
    return sum(abs(x - y) for point in ((16, 16), (48, 16), (16, 48), (48, 48))
               for x, y in zip(a.getpixel(point), b.getpixel(point)))


@pytest.fixture()
def seeing_model(monkeypatch):
    """A model that really picks the upright panel out of the grid it is sent."""
    def ask(uri):
        import base64
        data = base64.b64decode(uri.split(',', 1)[1])
        grid = Image.open(io.BytesIO(data)).convert('RGB')
        errors = []
        for i in range(4):
            x, y = (i % 2) * 600, (i // 2) * 600
            panel = grid.crop((x + 268, y + 288, x + 332, y + 352))
            errors.append(quadrant_error(panel, upright()))
        return 'ABCD'[errors.index(min(errors))]

    monkeypatch.setattr(orientation, '_ask', ask)


@pytest.mark.parametrize('turned', [0, 1, 2, 3])
def test_finds_the_correction_for_every_rotation(tmp_path, seeing_model, turned):
    path = tmp_path / 'photo.jpg'
    orientation._turned(upright(), turned).save(path, quality=95)
    assert orientation.clockwise_turns_needed(path) == (-turned) % 4


def answers(monkeypatch, replies):
    calls = []

    def ask(uri):
        calls.append(uri)
        return replies[len(calls) - 1]

    monkeypatch.setattr(orientation, '_ask', ask)
    return calls


def test_disagreeing_rounds_leave_the_photo_alone_and_stop_early(tmp_path, monkeypatch):
    path = tmp_path / 'photo.jpg'
    upright().save(path)
    calls = answers(monkeypatch, [None, None, 'A', 'A'])
    assert orientation.clockwise_turns_needed(path) is None
    assert len(calls) == 2


@pytest.mark.parametrize('panel', list('ABCD'))
def test_a_model_that_always_picks_one_panel_never_reaches_agreement(tmp_path, monkeypatch, panel):
    """Position bias must never become a rotation, for any photo. Journal photos
    are all stored as `<id>/attachment.jpg`, so several share a file name."""
    upright_image = upright()
    for i in range(20):
        path = tmp_path / str(i) / 'attachment.jpg'
        path.parent.mkdir()
        upright_image.save(path)
        monkeypatch.setattr(orientation, '_ask', lambda uri: panel)
        assert orientation.clockwise_turns_needed(path) is None


def test_photos_with_the_same_file_name_get_different_layouts(tmp_path, monkeypatch):
    layouts = set()
    for i in range(8):
        path = tmp_path / str(i) / 'attachment.jpg'
        path.parent.mkdir()
        upright().save(path)
        calls = answers(monkeypatch, [None] * 4)
        orientation.clockwise_turns_needed(path)
        layouts.add(calls[0])
    assert len(layouts) > 1


def jpeg(image) -> io.BytesIO:
    buf = io.BytesIO()
    image.save(buf, format='JPEG', quality=95)
    buf.seek(0)
    return buf


@pytest.fixture()
def vision(client, monkeypatch):
    """A caption model, and a chat model that is allowed to see photos."""
    monkeypatch.setattr('backend.ai.images.is_vision_configured', lambda: True)
    monkeypatch.setattr('backend.ai.audio_description.is_audio_configured', lambda: False)
    client.patch('/api/settings/ai', json={'llamaChatVision': True})


@pytest.fixture()
def queued(monkeypatch):
    """Record jobs instead of running them."""
    jobs = []
    monkeypatch.setattr('backend.ai.jobs.enqueue',
                        lambda kind, target=None, payload=None, **kw: jobs.append((kind, target, payload)))
    return jobs


def upload_journal(client, image):
    entry = client.post('/api/journal', json={'content': 'x'}).get_json()
    return client.post(f"/api/journal/{entry['id']}/attachments",
                       data={'file': (jpeg(image), 'p.jpg', 'image/jpeg')},
                       content_type='multipart/form-data').get_json()


def stored(table, media_id):
    row = get_db().execute(f'SELECT * FROM {table} WHERE id=?', (media_id,)).fetchone()
    return Image.open(photo_orientation.TABLES[table].resolve_stored_path(row['path'])).convert('RGB'), row


def test_upload_is_judged_before_it_is_captioned(client, vision, queued):
    a = upload_journal(client, upright())
    kinds = [k for k, target, _ in queued if target == a['id']]
    assert kinds == ['photo.orient', 'journal.transcribe_attachment']


def test_setting_off_queues_nothing(client, vision, queued):
    client.patch('/api/settings/ai', json={'autoRotatePhotos': False})
    a = upload_journal(client, upright())
    assert 'photo.orient' not in [k for k, target, _ in queued if target == a['id']]


def test_rotates_records_and_undoes(client, vision, queued, seeing_model):
    a = upload_journal(client, orientation._turned(upright(), 1))
    photo_orientation.orient('journal_attachments', a['id'])

    image, row = stored('journal_attachments', a['id'])
    assert quadrant_error(image, upright()) < 100
    assert (row['auto_rotation'], row['image_version']) == (3, 1)
    listed = client.get(f"/api/journal/{row['entry_id']}/attachments").get_json()[0]
    assert listed['url'].endswith('/file?v=1') and listed['autoRotation'] == 3

    for _ in range(2):  # a replayed undo changes nothing further
        assert client.post(f"/api/journal/attachments/{a['id']}/undo-rotation").status_code == 200
    image, row = stored('journal_attachments', a['id'])
    assert quadrant_error(image, orientation._turned(upright(), 1)) < 100
    assert (row['auto_rotation'], row['image_version']) == (0, 2)


def test_a_photo_rotated_by_hand_is_left_alone(client, vision, queued, monkeypatch):
    a = upload_journal(client, upright())
    client.post(f"/api/journal/attachments/{a['id']}/rotate")
    monkeypatch.setattr(orientation, '_ask', lambda uri: pytest.fail('asked the model'))
    photo_orientation.orient('journal_attachments', a['id'])
    assert stored('journal_attachments', a['id'])[1]['image_version'] == 1


@pytest.mark.parametrize('kind,table', [('food', 'food_media'), ('spending', 'spending_media')])
def test_meal_and_receipt_photos(client, vision, queued, seeing_model, kind, table):
    r = client.post(f'/api/{kind}', data={'media': (jpeg(orientation._turned(upright(), 2)), 'p.jpg', 'image/jpeg')},
                    content_type='multipart/form-data')
    assert r.status_code in (200, 201), r.get_json()
    media_id = next(t for k, t, _ in queued if k == 'photo.orient')
    photo_orientation.orient(table, media_id)
    image, row = stored(table, media_id)
    assert row['auto_rotation'] == 2 and quadrant_error(image, upright()) < 100
    assert client.post(f'/api/{kind}/media/{media_id}/undo-rotation').status_code == 200
    assert stored(table, media_id)[1]['auto_rotation'] == 0


def test_colour_profile_survives_rotation(tmp_path):
    from backend.imaging import rotate_clockwise

    path = tmp_path / 'p.jpg'
    upright().save(path, icc_profile=b'fake-profile')
    rotate_clockwise(path, 2)
    assert Image.open(path).info['icc_profile'] == b'fake-profile'


def test_the_gate_is_the_chat_models_vision_switch(client, vision, queued):
    """The grid goes to the chat model, so a caption model alone is not enough."""
    client.patch('/api/settings/ai', json={'llamaChatVision': False})
    a = upload_journal(client, upright())
    assert 'photo.orient' not in [k for k, target, _ in queued if target == a['id']]
    client.patch('/api/settings/ai', json={'llamaChatVision': True})
    b = upload_journal(client, upright())
    assert 'photo.orient' in [k for k, target, _ in queued if target == b['id']]


def test_switching_off_stops_photos_already_queued(client, vision, queued, monkeypatch):
    a = upload_journal(client, orientation._turned(upright(), 1))
    client.patch('/api/settings/ai', json={'autoRotatePhotos': False})
    monkeypatch.setattr(orientation, '_ask', lambda uri: pytest.fail('asked the model'))
    photo_orientation.orient('journal_attachments', a['id'])
    row = stored('journal_attachments', a['id'])[1]
    assert (row['auto_rotation'], row['image_version']) == (None, 0)


@pytest.fixture()
def gpu(monkeypatch, seeing_model):
    """The seeing model, behind a pause switch the test controls."""
    from backend.ai import service

    state = {'paused': False}
    seeing = orientation._ask

    def ask(uri):
        if state['paused']:
            raise service.InferencePaused('paused in the test')
        return seeing(uri)

    monkeypatch.setattr(orientation, '_ask', ask)
    return state


@pytest.fixture()
def captions(monkeypatch):
    """The CPU caption model, recording whether each photo it read was upright."""
    seen = []

    def caption(path, hint=None):
        image = Image.open(path).convert('RGB')
        seen.append(quadrant_error(image, upright()) < 100)
        return 'A photo.'

    monkeypatch.setattr('backend.ai.images.caption_image', caption)
    return seen


def job(kind, target):
    return get_db().execute('SELECT * FROM llm_jobs WHERE kind=? AND target_id=?',
                            (kind, target)).fetchone()


def test_a_caption_waits_out_a_pause_for_the_verdict(client, vision, gpu, captions):
    from backend.ai import jobs

    a = upload_journal(client, orientation._turned(upright(), 1))
    caption = job('journal.transcribe_attachment', a['id'])

    gpu['paused'] = True
    assert jobs.process_one(caption['id'])['error'] == 'paused'
    assert captions == []
    assert job('journal.transcribe_attachment', a['id'])['status'] == 'pending'
    assert job('photo.orient', a['id'])['status'] == 'pending'

    gpu['paused'] = False
    assert jobs.process_one(caption['id'])['ok']
    assert captions == [True], 'the caption read the photo the right way up'
    assert job('photo.orient', a['id'])['status'] == 'done'
    assert stored('journal_attachments', a['id'])[1]['auto_rotation'] == 3


@pytest.mark.parametrize('kind,table,job_kind', [
    ('food', 'food_media', 'food.describe_media'),
    ('spending', 'spending_media', 'spending.describe_media'),
])
def test_meal_and_receipt_descriptions_wait_too(client, vision, gpu, monkeypatch, kind, table, job_kind):
    from backend.ai import jobs

    read = []
    monkeypatch.setattr(f'backend.routes.{kind}.describe_{kind}_media', lambda media_id: read.append(media_id))
    client.post(f'/api/{kind}', data={'media': (jpeg(orientation._turned(upright(), 2)), 'p.jpg', 'image/jpeg')},
                content_type='multipart/form-data')
    media_id = get_db().execute(f'SELECT id FROM {table}').fetchone()['id']
    describe = job(job_kind, media_id)
    gpu['paused'] = True
    assert jobs.process_one(describe['id'])['error'] == 'paused' and read == []
    gpu['paused'] = False
    assert jobs.process_one(describe['id'])['ok'] and read == [media_id]
    assert stored(table, media_id)[1]['auto_rotation'] == 2


def test_a_long_pause_does_not_hold_the_caption_forever(client, vision, gpu, captions):
    from backend.ai import jobs

    a = upload_journal(client, orientation._turned(upright(), 1))
    get_db().execute("UPDATE llm_jobs SET created_at=created_at-? WHERE kind='photo.orient'",
                     (photo_orientation.VERDICT_WAIT_SECONDS + 1,))
    get_db().commit()
    gpu['paused'] = True
    assert jobs.process_one(job('journal.transcribe_attachment', a['id'])['id'])['ok']
    assert captions == [False]
    assert job('photo.orient', a['id'])['status'] == 'pending', 'still judged once the pause lifts'


def test_a_caption_with_the_feature_off_does_not_wait(client, vision, gpu, captions):
    from backend.ai import jobs

    a = upload_journal(client, orientation._turned(upright(), 1))
    client.patch('/api/settings/ai', json={'autoRotatePhotos': False})
    gpu['paused'] = True
    assert jobs.process_one(job('journal.transcribe_attachment', a['id'])['id'])['ok']
    assert captions == [False]
