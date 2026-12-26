"""Revision-checked journal, food and spending edits with transactional replay acknowledgements."""
import hashlib
import json
import time

from backend import authorship
from backend.routes.journal import _client_id, _close_screenshot_session, delete_journal_entry
from backend.tags import tags_json
from .feed import change_dict, database
from . import bookmarks, fic_edits


def apply(body):
    if not isinstance(body, dict) or set(body) != {
        'id', 'epoch', 'collection', 'recordId', 'baseRevision', 'action', 'data',
    }:
        raise ValueError('Expected id, epoch, collection, recordId, baseRevision, action and data')
    if not isinstance(body['id'], str) or not _client_id(body['id']):
        raise ValueError('Operation id must be a ULID')
    if not isinstance(body['recordId'], str) or not _client_id(body['recordId']):
        raise ValueError('Record id must be a ULID')
    if body['collection'] == 'fic_bookmarks':
        bookmarks.validate(body)
        return transact(body, bookmarks.mutate)
    if body['collection'] in ('fics', 'fic_chapter_reads'):
        fic_edits.validate(body)
        return transact(body, fic_edits.mutate)
    if body['collection'] == 'fic_chapter_reactions':
        fic_edits.validate_like(body)
        result = transact(body, fic_edits.mutate_like)
        from backend.fanfic import likes
        likes.start_push()
        return result
    if not isinstance(body['epoch'], str) or type(body['baseRevision']) is not int or body['baseRevision'] < 1:
        raise ValueError('An epoch and positive baseRevision are required')
    if body['collection'] == 'food_entries':
        return apply_food(body)
    if body['collection'] == 'spending_logs':
        return apply_spending(body)
    if body['collection'] != 'journal_entries' or body['action'] not in ('update', 'delete'):
        raise ValueError('This operation supports journal update/delete only')
    data = body['data']
    if not isinstance(data, dict) or set(data) - {'content', 'title', 'tags'}:
        raise ValueError('Only content, title and tags may be edited')
    if body['action'] == 'delete' and data:
        raise ValueError('Delete data must be empty')
    if body['action'] == 'update' and not data:
        raise ValueError('An update must contain at least one field')
    for field in ('content', 'title'):
        if field in data and not isinstance(data[field], str):
            raise ValueError(f'{field} must be text')
    if 'tags' in data and (not isinstance(data['tags'], list) or not all(isinstance(t, str) for t in data['tags'])):
        raise ValueError('tags must be a list of strings')
    result, status = transact(body, journal_mutation)
    if status == 200 and body['action'] != 'delete' and 'content' in body['data']:
        # After the transaction: the words name any event made from the photos.
        from backend.journal import photo_events
        photo_events.enqueue(body['recordId'])
    return result, status


FOOD_FIELDS = ('dish', 'place', 'notes')


def apply_food(body):
    # A meal's words, as the food log's own edit form changes them. Media is
    # added through the food routes, which replay by media id on their own.
    if body['action'] != 'update':
        raise ValueError('Food entries support update only')
    data = body['data']
    if not isinstance(data, dict) or not data or set(data) - set(FOOD_FIELDS):
        raise ValueError('Only dish, place and notes may be edited')
    if not all(isinstance(value, str) for value in data.values()):
        raise ValueError('Food fields must be text')
    return transact(body, food_mutation)


def food_mutation(db, body):
    current = _latest(db, body)
    if _stale(current, body):
        return _conflict(current)
    updates = {name: value.strip() or None for name, value in body['data'].items()}
    if 'notes' in updates:
        # As PATCH /api/food/<id>: a hand edit wins over the structuring pass.
        authorship.record_edit(db, 'food_entries', body['recordId'], 'notes', updates['notes'])
        updates['generated_notes'] = None
    updates['updated_at'] = int(time.time())
    setters = ','.join(f'"{name}"=?' for name in updates)
    db.execute(f'UPDATE food_entries SET {setters} WHERE id=?', [*updates.values(), body['recordId']])
    return {'operationId': body['id'], 'change': change_dict(_latest(db, body))}, 200


SPENDING_TEXT_FIELDS = ('merchant', 'category', 'notes')
SPENDING_FIELDS = (*SPENDING_TEXT_FIELDS, 'amountCents')


def apply_spending(body):
    # A purchase's words and amount, corrected on the phone after the receipt
    # was read. Media is added through /api/spending, which replays by id.
    if body['action'] != 'update':
        raise ValueError('Spending entries support update only')
    data = body['data']
    if not isinstance(data, dict) or not data or set(data) - set(SPENDING_FIELDS):
        raise ValueError('Only merchant, category, notes and amountCents may be edited')
    if not all(isinstance(data[f], str) for f in SPENDING_TEXT_FIELDS if f in data):
        raise ValueError('Spending text fields must be text')
    if 'amountCents' in data:
        cents = data['amountCents']
        if cents is not None and (type(cents) is not int or not 1 <= cents <= 100000000):
            raise ValueError('amountCents must be a whole number between 1 and 100000000, or null')
    return transact(body, spending_mutation)


def spending_mutation(db, body):
    current = _latest(db, body)
    if _stale(current, body):
        return _conflict(current)
    updates = {}
    for name, value in body['data'].items():
        if name == 'amountCents':
            updates['amount_cents'] = value
        else:
            updates[name] = value.strip()[:200 if name != 'notes' else 15000] or None
    if 'notes' in updates:
        # As PATCH /api/spending/<id>: a hand edit wins over the structuring pass.
        authorship.record_edit(db, 'spending_logs', body['recordId'], 'notes', updates['notes'])
        updates['generated_notes'] = None
    updates['updated_at'] = int(time.time())
    setters = ','.join(f'"{name}"=?' for name in updates)
    db.execute(f'UPDATE spending_logs SET {setters} WHERE id=?', [*updates.values(), body['recordId']])
    return {'operationId': body['id'], 'change': change_dict(_latest(db, body))}, 200


def _latest(db, body):
    return db.execute('SELECT * FROM mobile_sync_changes WHERE collection=? AND record_id=? ORDER BY sequence DESC LIMIT 1',
                      (body['collection'], body['recordId'])).fetchone()


def _stale(current, body):
    return current is None or current['payload'] is None or current['sequence'] != body['baseRevision']


def _conflict(current):
    return {'error': 'Record changed; keep your edit and resolve the conflict',
            'conflict': True, 'current': change_dict(current) if current else None}, 409


def journal_mutation(db, body):
    data = body['data']
    current = _latest(db, body)
    if _stale(current, body):
        result, status = _conflict(current)
    else:
        if body['action'] == 'delete':
            delete_journal_entry(db, body['recordId'])
        else:
            updates = {**data, 'updated_at': int(time.time())}
            if 'tags' in updates:
                updates['tags'] = tags_json(updates['tags'])
            authorship.record_edits(db, 'journal_entries', body['recordId'], updates)
            setters = ','.join(f'"{name}"=?' for name in updates)
            db.execute(f'UPDATE journal_entries SET {setters} WHERE id=?',
                       [*updates.values(), body['recordId']])
            _close_screenshot_session(db, body['recordId'])
        result, status = {'operationId': body['id'], 'change': change_dict(_latest(db, body))}, 200
    return result, status


def transact(body, mutate):
    fingerprint = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    with database(write=True) as db:
        previous = db.execute('SELECT * FROM mobile_sync_operations WHERE id=?', (body['id'],)).fetchone()
        if previous:
            if previous['request_hash'] != fingerprint:
                return {'error': 'Operation id already used for different content'}, 409
            return json.loads(previous['response']), previous['status']
        epoch = db.execute('SELECT id FROM mobile_sync_state').fetchone()[0]
        if epoch != body['epoch']:
            return {'error': 'Server history changed', 'resetRequired': True}, 410
        result, status = mutate(db, body)
        db.execute('INSERT INTO mobile_sync_operations(id,request_hash,response,status,created_at) VALUES (?,?,?,?,?)',
                   (body['id'], fingerprint, json.dumps(result), status, int(time.time())))
        return result, status
