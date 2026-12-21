"""The away profile's settings and its one state row (table away_profile_state).

Settings live on the `settings` row like the gaming lock's, read fresh every
tick so a change in Settings takes effect on the next one without a restart.
"""
import json
import time

MODES = ('auto', 'home', 'away')
MIN_AFTER_MINUTES, MAX_AFTER_MINUTES = 1, 24 * 60


def settings(db) -> dict:
    row = db.execute('SELECT * FROM settings WHERE id=1').fetchone()
    row = dict(row) if row else {}
    mode = row.get('away_profile_mode')
    minutes = row.get('away_after_minutes')
    return {
        'enabled': bool(row.get('away_profile_enabled')),
        'mode': mode if mode in MODES else 'auto',
        'afterMinutes': minutes if isinstance(minutes, int) and minutes >= MIN_AFTER_MINUTES else 20,
        'awayModel': (row.get('away_model') or '').strip(),
        'closeApps': bool(row.get('away_close_apps', 1)),
    }


def update_settings(db, changes: dict) -> dict:
    """Validate everything before writing anything, so a bad value in a PATCH
    cannot leave half of it applied."""
    columns: dict[str, object] = {}
    for key, value in changes.items():
        if key in ('enabled', 'closeApps'):
            if not isinstance(value, bool):
                raise ValueError(f'{key} must be true or false')
            columns['away_profile_enabled' if key == 'enabled' else 'away_close_apps'] = int(value)
        elif key == 'mode':
            if value not in MODES:
                raise ValueError(f'mode must be one of {", ".join(MODES)}')
            columns['away_profile_mode'] = value
        elif key == 'afterMinutes':
            if (not isinstance(value, int) or isinstance(value, bool)
                    or not MIN_AFTER_MINUTES <= value <= MAX_AFTER_MINUTES):
                raise ValueError(f'afterMinutes must be a whole number from {MIN_AFTER_MINUTES} to {MAX_AFTER_MINUTES}')
            columns['away_after_minutes'] = value
        elif key == 'awayModel':
            if not isinstance(value, str) or len(value.strip()) > 100:
                raise ValueError('awayModel must be a model alias of at most 100 characters')
            columns['away_model'] = value.strip()
        else:
            raise ValueError(f'Unknown away profile setting {key!r}')
    if columns:
        db.execute('INSERT OR IGNORE INTO settings(id, created_at, updated_at) VALUES (1, ?, ?)',
               (int(time.time()),) * 2)
        db.execute(f'UPDATE settings SET {", ".join(f"{c}=?" for c in columns)} WHERE id=1',
                   list(columns.values()))
        db.commit()
    return settings(db)


_FRESH = {'id': 1, 'applied': 'home', 'pending_since': None, 'applied_at': None, 'home_model': None,
          'applied_model': None, 'snapshot': None, 'last_error': None, 'updated_at': None, 'retry_after': None}


def state(db) -> dict:
    """Read only, and it has to stay so: this runs every minute with the
    feature off. An `INSERT OR IGNORE` here, even one that inserts nothing,
    opens a transaction on the shared connection and holds the write lock until
    somebody else commits, and every phone edit waits on that lock and fails."""
    found = db.execute('SELECT * FROM away_profile_state WHERE id=1').fetchone()
    row = dict(found) if found else dict(_FRESH)
    try:
        snapshot = json.loads(row['snapshot']) if row['snapshot'] else []
    except ValueError:
        snapshot = []
    row['snapshot'] = snapshot if isinstance(snapshot, list) else []
    return row


def save_state(db, **fields) -> None:
    """Write named columns of the state row; `snapshot` takes a list."""
    if 'snapshot' in fields:
        fields['snapshot'] = json.dumps(fields['snapshot']) if fields['snapshot'] else None
    fields.setdefault('updated_at', int(time.time()))
    db.execute('INSERT OR IGNORE INTO away_profile_state(id, applied) VALUES (1, ?)', ('home',))
    db.execute(f'UPDATE away_profile_state SET {", ".join(f"{c}=?" for c in fields)} WHERE id=1',
               list(fields.values()))
    db.commit()
