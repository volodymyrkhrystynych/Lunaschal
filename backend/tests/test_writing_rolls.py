"""Chaos Gacha and Celestial Grimoire: the vendored lists, the roll rules, the
ledger with its rerolls, and the routes."""
import random
import time

import pytest

from backend.db.connection import get_db
from backend.writing import discuss, gacha, rolls

pytestmark = pytest.mark.usefixtures('client')


def _project(**cols):
    now = int(time.time())
    get_db().execute(
        'INSERT INTO writing_projects(id, title, created_at, updated_at) VALUES (?,?,?,?)',
        ('p1', 'The Salt Roads', now, now))
    if cols:
        get_db().execute(f'UPDATE writing_projects SET {", ".join(f"{k}=?" for k in cols)} WHERE id=?',
                         (*cols.values(), 'p1'))
    get_db().commit()
    return get_db().execute("SELECT * FROM writing_projects WHERE id='p1'").fetchone()


def _chapter(words: int):
    now = int(time.time())
    get_db().execute(
        'INSERT INTO writing_chapters(id, project_id, title, content, created_at, updated_at)'
        " VALUES (?, 'p1', 'One', ?, ?, ?)", (f'c{words}', ' '.join(['word'] * words), now, now))
    get_db().commit()


# --- the lists --------------------------------------------------------------

def test_every_vendored_list_parses_with_descriptions():
    counts = gacha.counts()
    assert set(counts) == set(gacha.CATEGORIES)
    assert sum(counts.values()) > 3000
    for category in gacha.CATEGORIES:
        for e in gacha.entries(category):
            assert e.name and e.description and 0 < e.rarity <= 10.5


def test_the_parser_reads_the_lists_quirks():
    text = ('1. Iaijutsu,3.4\r\n#A refined blade art.\r\n'
            '2.Gate of Holding,6,8\nNo hash on this line (Tech)\n'
            '3. Arousal, 3.6\n#(Nsfw)Something.\n')
    es = gacha.parse(text, 'skill')
    assert [(e.name, e.rarity) for e in es] == [('Iaijutsu', 3.4), ('Gate of Holding', 6.8),
                                                ('Arousal', 3.6)]
    assert es[1].description == 'No hash on this line' and es[1].flags == {'noTech'}
    assert es[2].flags == {'noNsfw'} and '(Nsfw)' not in es[2].description


def test_rarity_labels_match_the_original():
    assert gacha.rarity_label(0.4)[0] == 'Trash'
    assert gacha.rarity_label(3.3)[0] == 'Rare'
    assert gacha.rarity_label(9.4)[0] == 'Transcendent'


# --- rolling ----------------------------------------------------------------

def test_a_seeded_roll_is_repeatable():
    a = gacha.roll('ability', 'gold', rng=random.Random(7))
    b = gacha.roll('ability', 'gold', rng=random.Random(7))
    assert a == b and a['category'] == 'ability' and a['tier'] == 'gold'


@pytest.mark.parametrize('tier', gacha.TIER_NAMES)
def test_a_ticket_stays_near_its_window(tier):
    _, lo, avg, hi = gacha.tier(tier)
    rng = random.Random(tier)
    results = [gacha.roll('random', tier, rng=rng)['rarity'] for _ in range(200)]
    assert all(lo - 0.2 <= r <= hi + 0.2 + 1e-9 for r in results)
    assert abs(sum(results) / len(results) - avg) < 0.6


def test_better_tickets_roll_rarer_things():
    rng = random.Random(3)
    mean = {t: sum(gacha.roll('trait', t, rng=rng)['rarity'] for _ in range(100)) / 100
            for t in ('bronze', 'gold', 'divine')}
    assert mean['bronze'] < mean['gold'] < mean['divine']


def test_filters_exclude_flagged_entries():
    flagged = {e.name for e in gacha.entries('familiar') if 'noCharacterFamiliars' in e.flags}
    assert flagged
    rng = random.Random(1)
    names = {gacha.roll('familiar', t, {'noCharacterFamiliars': True}, rng)['name']
             for t in gacha.TIER_NAMES for _ in range(30)}
    assert not names & flagged


def test_random_lands_in_a_real_category():
    rng = random.Random(5)
    assert {gacha.roll('random', 'silver', rng=rng)['category'] for _ in range(60)} <= set(gacha.CATEGORIES)


def test_unknown_ticket_or_category_is_refused():
    with pytest.raises(gacha.GachaError):
        gacha.roll('ability', 'copper')
    with pytest.raises(gacha.GachaError):
        gacha.roll('weapon', 'gold')


# --- grimoire points ----------------------------------------------------------

def test_points_follow_the_story_as_it_stands():
    assert rolls.points_earned(2500, 100) == 250
    assert rolls.points_earned(999, 100) == 99
    assert rolls.points_earned(2000, 50, bonus=10) == 110
    project = _project(grimoire_points_per_1000=100)
    _chapter(1500)
    _chapter(500)
    assert rolls.grimoire_points(get_db(), project)['earned'] == 200


# --- routes -------------------------------------------------------------------

def test_settings_round_trip_through_the_project(client):
    _project()
    resp = client.patch('/api/writing/projects/p1', json={
        'gachaEnabled': True, 'grimoireEnabled': True, 'grimoirePointsPer1000': 50,
        'grimoireBonusPoints': -5, 'gachaFilters': {'noNsfw': True, 'bogus': True}})
    assert resp.status_code == 200
    p = client.get('/api/writing/projects/p1').get_json()
    assert p['gachaEnabled'] is True and p['grimoireEnabled'] is True
    assert p['grimoirePointsPer1000'] == 50 and p['grimoireBonusPoints'] == -5
    assert p['gachaFilters'] == {'noNsfw': True, 'noTech': False, 'noCharacterFamiliars': False}
    assert client.patch('/api/writing/projects/p1', json={'gachaEnabled': 1}).status_code == 400
    bundle = client.get('/api/writing/projects/p1/bundle').get_json()
    assert bundle['project']['gachaEnabled'] is True


def test_gacha_rolls_and_rerolls_keep_history(client):
    _project(gacha_enabled=1)
    first = client.post('/api/writing/projects/p1/gacha/roll',
                        json={'tier': 'platinum', 'category': 'random'})
    assert first.status_code == 201
    first = first.get_json()
    assert first['requestedCategory'] == 'random' and first['category'] in gacha.CATEGORIES
    assert first['rarityName'] and first['colour'].startswith('#')

    redo = client.post(f'/api/writing/projects/p1/rolls/{first["id"]}/reroll').get_json()
    assert redo['tier'] == 'platinum' and redo['requestedCategory'] == 'random'
    assert redo['name'] != first['name']

    state = client.get('/api/writing/projects/p1/gacha').get_json()
    assert [r['id'] for r in state['kept']] == [redo['id']]
    assert [r['id'] for r in state['rerolled']] == [first['id']]
    assert state['rerolled'][0]['replacedBy'] == redo['id']
    assert len(state['tiers']) == 8 and 'random' in state['categories']
    assert 'Bronzdeck' in state['credit']

    again = client.post(f'/api/writing/projects/p1/rolls/{first["id"]}/reroll')
    assert again.status_code == 400

    noted = client.patch(f'/api/writing/projects/p1/rolls/{redo["id"]}', json={'note': 'Chapter 3'})
    assert noted.get_json()['note'] == 'Chapter 3'


def test_gacha_roll_needs_a_ticket_and_category(client):
    _project()
    assert client.post('/api/writing/projects/p1/gacha/roll',
                       json={'tier': 'gold'}).status_code == 400
    assert client.post('/api/writing/projects/p1/gacha/roll',
                       json={'tier': 'tin', 'category': 'item'}).status_code == 400
    assert client.post('/api/writing/projects/nope/gacha/roll',
                       json={'tier': 'gold', 'category': 'item'}).status_code == 404


def _entry(client, name, cost, domain='Magic'):
    resp = client.post('/api/writing/projects/p1/grimoire/entries',
                       json={'name': name, 'cost': cost, 'domain': domain, 'description': f'{name}!'})
    assert resp.status_code == 201
    return resp.get_json()


def test_grimoire_spends_points_and_refunds_a_reroll(client):
    _project(grimoire_enabled=1, grimoire_points_per_1000=100)
    _chapter(3000)  # 300 points
    cheap = _entry(client, 'Spark', 100)
    _entry(client, 'Ward', 200)
    _entry(client, 'Starfall', 900, domain='Cosmic')

    rolled = client.post('/api/writing/projects/p1/grimoire/roll', json={}).get_json()
    assert rolled['name'] in ('Spark', 'Ward') and rolled['system'] == 'grimoire'
    state = client.get('/api/writing/projects/p1/grimoire').get_json()
    assert state['points']['spent'] == rolled['cost']
    assert state['points']['available'] == 300 - rolled['cost']

    # Rerolling refunds and draws the other affordable one, never the same.
    redo = client.post(f'/api/writing/projects/p1/rolls/{rolled["id"]}/reroll').get_json()
    assert redo['name'] != rolled['name'] and redo['name'] in ('Spark', 'Ward')
    state = client.get('/api/writing/projects/p1/grimoire').get_json()
    assert state['points']['spent'] == redo['cost']
    assert [r['id'] for r in state['rerolled']] == [rolled['id']]

    # Nothing in Cosmic is affordable.
    resp = client.post('/api/writing/projects/p1/grimoire/roll', json={'domain': 'Cosmic'})
    assert resp.status_code == 400 and 'Not enough points' in resp.get_json()['error']

    # Editing or deleting an entry never rewrites what was rolled.
    client.patch(f'/api/writing/projects/p1/grimoire/entries/{cheap["id"]}', json={'name': 'Big Spark'})
    client.delete(f'/api/writing/projects/p1/grimoire/entries/{cheap["id"]}')
    names = {r['name'] for r in client.get('/api/writing/projects/p1/grimoire').get_json()['kept']}
    assert names == {redo['name']}


def test_grimoire_never_rolls_what_is_already_held(client):
    _project(grimoire_enabled=1, grimoire_points_per_1000=1000)
    _chapter(1000)
    _entry(client, 'Only', 10)
    assert client.post('/api/writing/projects/p1/grimoire/roll', json={}).status_code == 201
    resp = client.post('/api/writing/projects/p1/grimoire/roll', json={})
    assert resp.status_code == 400 and 'already held' in resp.get_json()['error']


def test_an_empty_grimoire_says_so(client):
    _project(grimoire_enabled=1)
    resp = client.post('/api/writing/projects/p1/grimoire/roll', json={})
    assert resp.status_code == 400 and 'Add entries' in resp.get_json()['error']


def test_entry_validation(client):
    _project()
    assert client.post('/api/writing/projects/p1/grimoire/entries', json={'cost': 5}).status_code == 400
    assert client.post('/api/writing/projects/p1/grimoire/entries',
                       json={'name': 'X', 'cost': -1}).status_code == 400
    assert client.patch('/api/writing/projects/p1/grimoire/entries/nope',
                        json={'name': 'Y'}).status_code == 404


# --- the discussion -----------------------------------------------------------

def test_the_discussion_knows_what_was_rolled_only_when_enabled(client):
    _project(gacha_enabled=0, grimoire_enabled=0)
    rolled = client.post('/api/writing/projects/p1/gacha/roll',
                         json={'tier': 'gold', 'category': 'skill'}).get_json()
    assert rolled['name'] not in discuss.system_prompt('p1')

    client.patch('/api/writing/projects/p1', json={'gachaEnabled': True})
    prompt = discuss.system_prompt('p1')
    assert 'Chaos Gacha' in prompt and rolled['name'] in prompt

    redo = client.post(f'/api/writing/projects/p1/rolls/{rolled["id"]}/reroll').get_json()
    prompt = discuss.system_prompt('p1')
    assert redo['name'] in prompt and f'- {rolled["name"]} (' not in prompt

    client.patch('/api/writing/projects/p1', json={'grimoireEnabled': True})
    assert 'points available' in discuss.system_prompt('p1')


def test_a_reroll_that_cannot_be_made_keeps_the_old_roll(client):
    _project(grimoire_enabled=1, grimoire_points_per_1000=1000)
    _chapter(1000)
    _entry(client, 'Only', 10)
    rolled = client.post('/api/writing/projects/p1/grimoire/roll', json={}).get_json()
    resp = client.post(f'/api/writing/projects/p1/rolls/{rolled["id"]}/reroll')
    assert resp.status_code == 400
    state = client.get('/api/writing/projects/p1/grimoire').get_json()
    assert [r['id'] for r in state['kept']] == [rolled['id']] and state['rerolled'] == []
    assert state['points']['spent'] == 10
