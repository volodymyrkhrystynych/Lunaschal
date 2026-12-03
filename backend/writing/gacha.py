"""The Chaos Gacha: an author-directed roll for a book, on Bronzdeck's lists.

The entries in `gacha_data/` are Bronzdeck's Chaos Gacha
(https://github.com/Bronzdeck/ChaosGacha), vendored with credit as its README
asks; see `gacha_data/README.md`. This module is our own reading of them and of
the rules the original app rolls by — not a copy of its code.

How a roll works, matching the original so a result feels the same:

- **A ticket is a rarity window.** Bronze through Divine each name a
  (min, avg, max); the average is where the ticket's luck centres.
- **First a target rarity, then an entry near it.** The target is drawn on a
  0.1 grid in (min, max], each step weighted 4^-|avg − step|, so every tier
  above the average is four times rarer per point. Then one entry within ±0.2
  of the target is drawn, weighted the same way. A target with nothing near it
  is drawn again. Because of that ±0.2, a result can sit just outside the
  window — the original behaves the same.
- **"Odds" is the entry's share of the ticket's whole pool** — its weight over
  the sum of every in-window entry's weight — the percentage the original
  shows beside a result.

Pure and DB-free: the caller supplies the `random.Random`, so a test can seed it.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).parent / 'gacha_data'

CATEGORIES = ('ability', 'item', 'familiar', 'trait', 'skill')

# (name, min, avg, max), the original's presets.
TIERS = (
    ('bronze', 0.1, 1.3, 3.3),
    ('silver', 0.5, 2.3, 4.3),
    ('gold', 1.5, 3.3, 5.3),
    ('platinum', 2.5, 4.3, 6.3),
    ('diamond', 3.5, 5.3, 7.3),
    ('legendary', 4.5, 6.3, 8.3),
    ('mythical', 5.5, 7.3, 9.3),
    ('divine', 6.5, 8.3, 10.0),
)
TIER_NAMES = tuple(t[0] for t in TIERS)

# Upper bound (exclusive), name, colour — the original's labels and colours.
RARITIES = (
    (1.0, 'Trash', '#a39589'),
    (2.0, 'Common', '#9c7e5a'),
    (3.0, 'Uncommon', '#aed1d1'),
    (4.0, 'Rare', '#11d939'),
    (5.0, 'Elite', '#1172d9'),
    (6.0, 'Epic', '#6811d9'),
    (7.0, 'Legendary', '#f7d40a'),
    (8.0, 'Mythical', '#fc61ff'),
    (9.0, 'Divine', '#ff8c00'),
    (float('inf'), 'Transcendent', '#ff0000'),
)

# Content markers in a description, and the filter that drops entries with it.
MARKERS = {'Nsfw': 'noNsfw', 'Tech': 'noTech', 'Character': 'noCharacterFamiliars'}
FILTERS = tuple(MARKERS.values())

CREDIT = ('Chaos Gacha entries by Bronzdeck — github.com/Bronzdeck/ChaosGacha')

_HEADING = re.compile(r'^\s*(\d+)\.\s*(.*?)\s*,\s*(\d+(?:[.,]\d+)?)\s*$')
_MARKER = re.compile(r'\((' + '|'.join(MARKERS) + r')\)')


class GachaError(ValueError):
    """A roll that cannot be made. The message is shown to the author."""


@dataclass(frozen=True)
class Entry:
    category: str
    name: str
    rarity: float
    description: str
    flags: frozenset[str]


def rarity_label(rarity: float) -> tuple[str, str]:
    for bound, name, colour in RARITIES:
        if rarity < bound:
            return name, colour
    return RARITIES[-1][1], RARITIES[-1][2]


def parse(text: str, category: str) -> list[Entry]:
    """`N. Name, rarity` headings, each followed by description lines (most,
    not all, starting with `#`). `6,8` is read as 6.8 — a typo the lists make."""
    entries: list[Entry] = []
    current: dict | None = None

    def close():
        if current is None:
            return
        description = ' '.join(current['lines']).strip()
        flags = frozenset(MARKERS[m] for m in _MARKER.findall(description))
        description = re.sub(r'\s{2,}', ' ', _MARKER.sub('', description)).strip()
        entries.append(Entry(category, current['name'], current['rarity'], description, flags))

    for raw in text.splitlines():
        line = raw.strip()
        m = _HEADING.match(line)
        if m and m.group(2):
            close()
            current = {'name': m.group(2).strip(),
                       'rarity': round(float(m.group(3).replace(',', '.')), 1),
                       'lines': []}
        elif current is not None and line:
            current['lines'].append(line.lstrip('#').strip())
    close()
    return entries


@lru_cache(maxsize=None)
def entries(category: str) -> tuple[Entry, ...]:
    if category not in CATEGORIES:
        raise GachaError(f'Unknown category: {category}')
    path = DATA_DIR / f'{category}.txt'
    return tuple(parse(path.read_text(encoding='utf-8'), category))


def tier(name: str) -> tuple[str, float, float, float]:
    for t in TIERS:
        if t[0] == name:
            return t
    raise GachaError(f'Unknown ticket: {name}')


def _weight(avg: float, rarity: float) -> float:
    return 4.0 ** -abs(avg - rarity)


def roll(category: str, tier_name: str, filters: dict | None = None,
         rng: random.Random | None = None) -> dict:
    """One pull. `category` may be 'random'. Returns the entry as a dict with
    its rarity label, colour and odds."""
    rng = rng or random.Random()
    _, lo, avg, hi = tier(tier_name)
    if category == 'random':
        category = rng.choice(CATEGORIES)
    active = {k for k, v in (filters or {}).items() if v and k in FILTERS}
    pool = [e for e in entries(category) if not (e.flags & active)]
    if not pool:
        raise GachaError('Every entry in that category is filtered out')

    window_weight = sum(_weight(avg, e.rarity) for e in pool if lo < e.rarity <= hi)
    steps = []
    k = 1
    while round(lo + 0.1 * k, 1) <= hi:
        steps.append(round(lo + 0.1 * k, 1))
        k += 1
    step_weights = [_weight(avg, s) for s in steps]

    for _ in range(1000):
        target = rng.choices(steps, step_weights)[0]
        near = [e for e in pool if abs(e.rarity - target) <= 0.2 + 1e-9]
        if not near:
            continue
        pick = rng.choices(near, [_weight(avg, e.rarity) for e in near])[0]
        label, colour = rarity_label(pick.rarity)
        odds = 100 * _weight(avg, pick.rarity) / window_weight if window_weight else 0.0
        return {'category': category, 'tier': tier_name, 'name': pick.name,
                'rarity': pick.rarity, 'rarityName': label, 'colour': colour,
                'odds': round(odds, 2), 'description': pick.description}
    raise GachaError('Nothing in that category is near this ticket’s rarity')


def counts() -> dict[str, int]:
    return {c: len(entries(c)) for c in CATEGORIES}
