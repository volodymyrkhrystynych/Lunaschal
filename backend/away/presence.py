"""Is the phone at Home right now? — from the location trail alone.

Pure over a database handle and a clock: no network, no model. Three answers,
and the third matters: `unknown` is "the trail cannot say", and the caller
holds whatever profile it is in rather than guessing. A phone with no signal
in a basement is not a phone that left home.

Why this is not just `lookup.latest_fix`: the phone records a *stay* as one
row at arrival (a geofence `region` or a `visit`) and nothing more until it
moves, so ten hours at home is a ten-hour-old row. A freshness window on the
newest fix would call a long evening at home "unknown". The open stay is the
evidence, believed for `lookup.OPEN_STAY_S` the way the trail's own lookups do.
A *closed* stay (it has a departure) says the phone left, whichever place it
was, and is believed only briefly — after that the newer fixes should speak.
"""
from dataclasses import dataclass

from backend.location import lookup, trail
from backend.location.whereabouts import match
from backend.day_boundary import day_key_for
from backend.place_roles import roles_on

# A moving or coarse fix says where the phone was when taken; past this it
# says nothing about now.
FIX_FRESH_S = 3 * 3600
# After a stay closes, how long that closure alone is evidence of "away".
DEPARTURE_FRESH_S = 3 * 3600
_STAY_KINDS = ('visit', 'region')


@dataclass(frozen=True)
class Presence:
    state: str          # 'home' | 'away' | 'unknown'
    reason: str         # why, for the log and the Settings panel
    evidence_ts: float | None = None


def _fix(row) -> trail.Fix:
    return trail.Fix(row['fix_ts'], row['latitude'], row['longitude'], row['kind'],
                     row['accuracy_m'], row['departed_ts'], row['place_id'])


def read(db, now: float) -> Presence:
    home = roles_on(db, day_key_for(now))['home']
    if home is None:
        return Presence('unknown', 'no Home place is saved')
    rows = db.execute(
        'SELECT latitude, longitude, kind, accuracy_m, fix_ts, departed_ts, place_id'
        ' FROM location_points ORDER BY COALESCE(departed_ts, fix_ts) DESC LIMIT 20').fetchall()
    for row in rows:
        ceiling = trail.MAX_ACCURACY_M.get(row['kind'], 0.0)
        if row['accuracy_m'] is not None and row['accuracy_m'] > ceiling:
            continue
        fix = _fix(row)
        if row['kind'] in _STAY_KINDS:
            if row['departed_ts'] is None:
                if now - row['fix_ts'] > lookup.OPEN_STAY_S:
                    return Presence('unknown', 'the newest stay has been open too long to trust',
                                    row['fix_ts'])
                return _where(fix, home, row['fix_ts'], 'in a stay')
            if now - row['departed_ts'] > DEPARTURE_FRESH_S:
                return Presence('unknown', 'the last stay ended too long ago to say where the phone is',
                                row['departed_ts'])
            return Presence('away', 'the phone left its last stay', row['departed_ts'])
        if now - row['fix_ts'] > FIX_FRESH_S:
            return Presence('unknown', 'the newest fix is too old', row['fix_ts'])
        return _where(fix, home, row['fix_ts'], 'at a fix')
    return Presence('unknown', 'no trustworthy fix on the trail')


def _where(fix: trail.Fix, home, ts: float, how: str) -> Presence:
    if match(fix, [home]) is not None:
        return Presence('home', f'{how} inside Home', ts)
    return Presence('away', f'{how} outside Home', ts)
