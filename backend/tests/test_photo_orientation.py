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
def vision(monkeypatch):
    monkeypatch.setattr('backend.ai.images.is_vision_configured', lambda: True)
    monkeypatch.setattr('backend.ai.audio_description.is_audio_configured', lambda: False)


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
