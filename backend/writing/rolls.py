"""What a book has rolled on its Chaos Gacha and Celestial Grimoire.

Both are author-directed: nothing rolls on a schedule, the author presses Roll
when the story wants it. The server makes every roll, so the ledger has one
source of truth however many devices the book is open on.

- **The Gacha** (`backend/writing/gacha.py`) draws from Bronzdeck's lists with
  a ticket tier and category the author picks per roll. No inventory.
- **The Grimoire** draws from the author's own list (`writing_grimoire_entries`),
  paid for with points earned from words: `floor(words × rate / 1000) + bonus`,
  where `words` is the story **as it stands** — the sum of its chapters now —
  so cutting a chapter takes its points back, as the forge-style rules expect.
  Only entries the book can afford and does not already hold are drawn.
- **A reroll keeps history.** The old row gets `rerolled_at` and `replaced_by`
  and leaves the kept list; a rerolled grimoire roll's cost stops counting
  (a refund), and the redraw excludes what was just rerolled.
"""
from __future__ import annotations

import json
import random
import threading
import time

from ulid import ULID

from backend.writing import gacha
from backend.writing.chapters import word_count

# One roll at a time: "can I afford it / do I already hold it" and the insert
# must see the same ledger.
_lock = threading.Lock()

MAX_NOTE = 4000


class RollError(ValueError):
    """A roll that cannot be made. The message is shown to the author."""


def roll_dict(row) -> dict:
    return {
        'id': row['id'], 'system': row['system'], 'category': row['category'],
        'requestedCategory': row['requested_category'], 'tier': row['tier'],
        'name': row['name'], 'rarity': row['rarity'], 'cost': row['cost'],
        'rarityName': gacha.rarity_label(row['rarity'])[0] if row['rarity'] is not None else None,
        'colour': gacha.rarity_label(row['rarity'])[1] if row['rarity'] is not None else None,
        'description': row['description'], 'entryId': row['entry_id'], 'note': row['note'],
        'rerolledAt': row['rerolled_at'], 'replacedBy': row['replaced_by'],
        'createdAt': row['created_at'],
    }


def entry_dict(row) -> dict:
    return {'id': row['id'], 'name': row['name'], 'domain': row['domain'], 'cost': row['cost'],
            'description': row['description'], 'position': row['position']}


def filters_of(project) -> dict:
    try:
        value = json.loads(project['gacha_filters'] or '{}')
    except (TypeError, ValueError):
        return {}
    return {k: bool(value.get(k)) for k in gacha.FILTERS} if isinstance(value, dict) else {}


def ledger(db, project_id: str, system: str) -> list[dict]:
    rows = db.execute(
        'SELECT * FROM writing_rolls WHERE project_id=? AND system=? ORDER BY created_at DESC, id DESC',
        (project_id, system)).fetchall()
    return [roll_dict(r) for r in rows]


def story_words(db, project_id: str) -> int:
    rows = db.execute('SELECT content FROM writing_chapters WHERE project_id=?', (project_id,))
    return sum(word_count(r['content']) for r in rows)


def points_earned(words: int, rate: int, bonus: int = 0) -> int:
    return max(0, words) * max(0, rate) // 1000 + bonus


def grimoire_points(db, project) -> dict:
    words = story_words(db, project['id'])
    rate = project['grimoire_points_per_1000']
    bonus = project['grimoire_bonus_points']
    earned = points_earned(words, rate, bonus)
    spent = db.execute(
        "SELECT COALESCE(SUM(cost), 0) FROM writing_rolls WHERE project_id=? AND system='grimoire'"
        ' AND rerolled_at IS NULL', (project['id'],)).fetchone()[0]
    return {'words': words, 'rate': rate, 'bonus': bonus, 'earned': earned,
            'spent': spent, 'available': earned - spent}


def _insert(db, project_id: str, system: str, **cols) -> str:
    now = int(time.time())
    roll_id = str(ULID())
    db.execute(
        'INSERT INTO writing_rolls(id, project_id, system, category, requested_category, tier,'
        ' name, rarity, cost, description, entry_id, created_at, updated_at)'
        ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (roll_id, project_id, system, cols.get('category') or '', cols.get('requested_category'),
         cols.get('tier'), cols['name'], cols.get('rarity'), cols.get('cost'),
         cols.get('description') or '', cols.get('entry_id'), now, now))
    db.execute('UPDATE writing_projects SET updated_at=? WHERE id=?', (now, project_id))
    return roll_id


def _pick_gacha(project, category: str, tier: str, rng, exclude: str | None = None) -> dict:
    filters = filters_of(project)
    for _ in range(20):
        result = gacha.roll(category, tier, filters, rng)
        if result['name'] != exclude:
            break
    return dict(category=result['category'], requested_category=category, tier=tier,
                name=result['name'], rarity=result['rarity'], description=result['description'])


def _pick_grimoire(db, project, domain: str | None, rng, *, retiring=None) -> dict:
    """`retiring` is a kept roll about to be rerolled: its cost counts as
    refunded, and neither it nor its entry can be drawn again."""
    available = grimoire_points(db, project)['available']
    held = {r['entry_id'] for r in db.execute(
        "SELECT entry_id FROM writing_rolls WHERE project_id=? AND system='grimoire'"
        ' AND rerolled_at IS NULL AND entry_id IS NOT NULL', (project['id'],))}
    if retiring is not None:
        available += retiring['cost'] or 0
    rows = db.execute('SELECT * FROM writing_grimoire_entries WHERE project_id=?',
                      (project['id'],)).fetchall()
    if not rows:
        raise RollError('Add entries to the Grimoire before rolling')
    pool = [r for r in rows if (not domain or r['domain'] == domain)]
    if not pool:
        raise RollError(f'No Grimoire entries in {domain}')
    pool = [r for r in pool if r['id'] not in held]
    if not pool:
        raise RollError('Every entry there is already held')
    affordable = [r for r in pool if r['cost'] <= available]
    if not affordable:
        cheapest = min(r['cost'] for r in pool)
        raise RollError(f'Not enough points: {available} available, the cheapest costs {cheapest}')
    pick = rng.choice(affordable)
    return dict(category=pick['domain'], requested_category=domain or None, name=pick['name'],
                cost=pick['cost'], description=pick['description'], entry_id=pick['id'])


def roll(db, project, system: str, *, category: str | None = None, tier: str | None = None,
         rng: random.Random | None = None) -> dict:
    rng = rng or random.Random()
    with _lock:
        try:
            if system == 'gacha':
                if category not in (*gacha.CATEGORIES, 'random'):
                    raise RollError('Choose a category')
                if tier not in gacha.TIER_NAMES:
                    raise RollError('Choose a ticket')
                cols = _pick_gacha(project, category, tier, rng)
            else:
                cols = _pick_grimoire(db, project, category or None, rng)
        except gacha.GachaError as e:
            raise RollError(str(e)) from e
        roll_id = _insert(db, project['id'], system, **cols)
        db.commit()
    return roll_dict(db.execute('SELECT * FROM writing_rolls WHERE id=?', (roll_id,)).fetchone())


def reroll(db, project, roll_id: str, rng: random.Random | None = None) -> dict:
    """Retire one kept roll and draw again with the same parameters. The
    replacement is drawn before anything is written, so a redraw that cannot
    be made leaves the old roll kept — no rollback, since the connection is
    shared between request threads (backend/writing/revisioned.py)."""
    rng = rng or random.Random()
    with _lock:
        old = db.execute('SELECT * FROM writing_rolls WHERE id=? AND project_id=?',
                         (roll_id, project['id'])).fetchone()
        if old is None:
            raise LookupError(roll_id)
        if old['rerolled_at'] is not None:
            raise RollError('That roll was already rerolled')
        try:
            if old['system'] == 'gacha':
                cols = _pick_gacha(project, old['requested_category'] or old['category'],
                                   old['tier'], rng, exclude=old['name'])
            else:
                cols = _pick_grimoire(db, project, old['requested_category'], rng, retiring=old)
        except gacha.GachaError as e:
            raise RollError(str(e)) from e
        new_id = _insert(db, project['id'], old['system'], **cols)
        now = int(time.time())
        db.execute('UPDATE writing_rolls SET rerolled_at=?, replaced_by=?, updated_at=? WHERE id=?',
                   (now, new_id, now, roll_id))
        db.commit()
    return roll_dict(db.execute('SELECT * FROM writing_rolls WHERE id=?', (new_id,)).fetchone())


def kept_summary(db, project, limit: int = 40) -> str:
    """The discussion prompt's view of what the protagonist has: kept rolls of
    each enabled system, newest last, capped."""
    lines: list[str] = []
    for system, enabled, label in (('gacha', project['gacha_enabled'], 'Chaos Gacha'),
                                   ('grimoire', project['grimoire_enabled'], 'Celestial Grimoire')):
        if not enabled:
            continue
        rows = db.execute(
            'SELECT * FROM writing_rolls WHERE project_id=? AND system=? AND rerolled_at IS NULL'
            ' ORDER BY created_at DESC, id DESC LIMIT ?', (project['id'], system, limit)).fetchall()
        head = label
        if system == 'grimoire':
            pts = grimoire_points(db, project)
            head += f' ({pts["available"]} points available, {pts["rate"]} per 1000 words)'
        if not rows and system == 'gacha':
            continue
        lines.append(f'{head}:')
        for r in reversed(rows):
            if system == 'gacha':
                tag = f'{gacha.rarity_label(r["rarity"])[0]} {r["category"]}, {r["rarity"]}'
            else:
                tag = f'{r["category"] or "grimoire"}, {r["cost"]} pts'
            desc = (r['description'] or '').strip()
            if len(desc) > 300:
                desc = desc[:297] + '…'
            note = f' Author\'s note: {r["note"].strip()}' if (r['note'] or '').strip() else ''
            lines.append(f'- {r["name"]} ({tag}): {desc}{note}')
        if not rows:
            lines.append('- nothing rolled yet')
    return '\n'.join(lines)
