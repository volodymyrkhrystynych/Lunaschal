"""The away profile: when the phone is away from Home, free the card; when it
is back, put everything as it was.

Away means two things happen on this machine, and only because nobody is at
it: the desktop apps that hold VRAM are closed (and remembered), and the chat
model is switched to a preset with room for bigger batches. Home reverses both.

Every effect is behind an injected seam (`desktop`, `switch_model`,
`read_presence`) so the whole machine is tested with no desktop, no router and
no phone. Rules the tests pin:

* `applied` is what the machine IS in, and it moves last. The snapshot and the
  alias to return to are written *before* anything is closed or switched, so a
  crash half way leaves a state the next tick can finish from.
* A snapshot is merged into whatever is already stored, never replacing it: a
  second go-away after a crash sees the apps already closed and must not forget
  they were open.
* The model is restored only if it is still the one this module put there. An
  alias the user picked while away is theirs.
* Windows already open are never reopened (a duplicate Discord), and an app
  that will not come back is retried a few ticks, then reported, not looped on.
* `unknown` presence holds the current profile; it never flips anything.
* Switching it off puts the machine home, so turning the feature off cannot
  strand it away.
* Automatic changes wait for the chat to go quiet. "Away" is exactly when the
  phone is the one talking to this server, and a model swap takes a minute — it
  must not land in the middle of a reply. A manual override does not wait: it
  was asked for.
"""
import logging
import time
from typing import Protocol

from backend.away import presence as presence_mod
from backend.away import profile

logger = logging.getLogger(__name__)

MAX_REOPEN_TRIES = 3
# How long the chat must have been silent before the model may be swapped.
QUIET_SECONDS = 120


class Desktop(Protocol):
    def snapshot(self) -> list[dict]:
        """The open windows this profile would close. Read-only."""

    def close(self, snapshot: list[dict]) -> None:
        """Close what `snapshot` names."""

    def reopen(self, snapshot: list[dict]) -> list[dict]:
        """Bring each entry back; return the ones that did not come back."""


def _want(db, cfg: dict, st: dict, read_presence, now: int) -> tuple[str | None, str]:
    """(profile wanted, why); None is "hold what you are doing" — the phone is
    unreadable, or has not been away long enough. That is not the same as
    wanting home: a leftover snapshot means *finish reopening* only for the
    latter, and means *carry on closing* after a crash in the middle of going
    away. Keeps `pending_since` — the moment the phone was first seen away —
    in step with what it saw."""
    if not cfg['enabled']:
        return 'home', 'the away profile is switched off'
    if cfg['mode'] in ('home', 'away'):
        return cfg['mode'], f"held {cfg['mode']} by hand"
    seen = read_presence(db, now)
    if seen.state == 'home':
        if st['pending_since'] is not None:
            profile.save_state(db, pending_since=None)
        return 'home', seen.reason
    if seen.state == 'unknown':
        return None, f'holding: {seen.reason}'
    since = st['pending_since']
    if since is None:
        since = now
        profile.save_state(db, pending_since=now)
    waited = now - since
    if waited >= cfg['afterMinutes'] * 60:
        return 'away', seen.reason
    return None, f"away for {waited // 60} of {cfg['afterMinutes']} minutes"


def _go_away(db, cfg, st, now, desktop, switch_model, get_model) -> list[str]:
    errors: list[str] = []
    if cfg['closeApps']:
        try:
            fresh = desktop.snapshot()
            known = {e['name'] for e in st['snapshot']}
            merged = st['snapshot'] + [e for e in fresh if e['name'] not in known]
            profile.save_state(db, snapshot=merged)
            desktop.close(fresh)
        except Exception as e:
            logger.exception('away profile: closing apps failed')
            errors.append(f'closing apps: {e}')
    target = cfg['awayModel']
    try:
        current = get_model()
        if target and target != current:
            # `current` is not the away alias here, so it is the truthful alias
            # to return to — even over one stored by an earlier, interrupted run.
            profile.save_state(db, home_model=current)
            switch_model(target)
    except Exception as e:
        logger.exception('away profile: switching the model failed')
        errors.append(f'switching the model: {e}')
    profile.save_state(db, applied='away', applied_at=now, last_error='; '.join(errors) or None)
    return errors


def _go_home(db, cfg, st, now, desktop, switch_model, get_model) -> list[str]:
    errors: list[str] = []
    try:
        back = st['home_model']
        if back and cfg['awayModel'] and get_model() == cfg['awayModel'] and back != cfg['awayModel']:
            switch_model(back)
    except Exception as e:
        logger.exception('away profile: restoring the model failed')
        errors.append(f'restoring the model: {e}')
    remaining = _reopen(st['snapshot'], desktop, errors)
    profile.save_state(db, applied='home', applied_at=now, pending_since=None, home_model=None,
                       snapshot=remaining, last_error='; '.join(errors) or None)
    return errors


def _reopen(snapshot: list[dict], desktop, errors: list[str]) -> list[dict]:
    """Reopen the snapshot; the entries still to retry (a try is spent on each)."""
    if not snapshot:
        return []
    try:
        failed = desktop.reopen(snapshot)
    except Exception as e:
        logger.exception('away profile: reopening apps failed')
        errors.append(f'reopening apps: {e}')
        failed = snapshot
    remaining = []
    for entry in failed:
        tries = int(entry.get('tries', 0)) + 1
        if tries >= MAX_REOPEN_TRIES:
            errors.append(f"{entry['name']} did not reopen after {tries} tries")
        else:
            remaining.append({**entry, 'tries': tries})
    return remaining


def gpu_quiet() -> bool:
    """No chat turn running or queued, and none finished in the last
    QUIET_SECONDS (the same test the other schedulers apply before a long job)."""
    from backend.ai import service
    return not service.interactive_active() and service.idle_seconds() >= QUIET_SECONDS


def tick(db, now: int | None = None, *, desktop: Desktop, switch_model, get_model,
         read_presence=presence_mod.read, is_quiet=gpu_quiet) -> dict:
    now = int(time.time() if now is None else now)
    cfg = profile.settings(db)
    st = profile.state(db)
    want, why = _want(db, cfg, st, read_presence, now)
    st = profile.state(db)
    if (want is not None and cfg['enabled'] and cfg['mode'] == 'auto'
            and (want != st['applied'] or (want == 'home' and st['snapshot'])) and not is_quiet()):
        return {'action': 'deferred', 'applied': st['applied'], 'reason': f'{why}; waiting for the chat to go quiet',
                'errors': []}
    if want == 'away' and st['applied'] != 'away':
        errors = _go_away(db, cfg, st, now, desktop, switch_model, get_model)
        action = 'went_away'
    elif want == 'home' and st['applied'] != 'home':
        errors = _go_home(db, cfg, st, now, desktop, switch_model, get_model)
        action = 'went_home'
    elif want == 'home' and st['snapshot']:
        # Home already, but an app has not come back yet: finish the job.
        errors: list[str] = []
        remaining = _reopen(st['snapshot'], desktop, errors)
        profile.save_state(db, snapshot=remaining, last_error='; '.join(errors) or st['last_error'])
        action = 'retried'
    else:
        errors, action = [], 'none'
    if action != 'none':
        logger.info('away profile: %s (%s)%s', action, why, f' errors={errors}' if errors else '')
    return {'action': action, 'applied': profile.state(db)['applied'], 'reason': why, 'errors': errors}
