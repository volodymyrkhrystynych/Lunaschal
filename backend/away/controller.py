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
* The model is restored only if it is still the one this module put there (the
  alias it wrote down, not the setting, which may have been edited since). An
  alias the user picked while away is theirs. What to return to is forgotten
  only once it has been returned to.
* The roomier model is loaded only onto a card that was actually cleared, only
  in place of its own home preset, and it must load: if it does not, the old
  one is put back, because the phone is the only client left to find out.
* Windows already open are never reopened (a duplicate Discord), and an app
  that will not come back is retried a few ticks, then reported, not looped on.
* `unknown` presence holds the current profile; it never flips anything.
* Switching it off puts the machine home, so turning the feature off cannot
  strand it away.
* Every model swap happens inside `service.exclusive()`: admission stops, the
  background calls in flight are handed back (their jobs stay `pending`, never
  `error`), and a reply being streamed is waited for, so an unload can never
  land in the middle of one. A quiet check alone could not promise that: a chat
  could start between the check and the unload. Calls that queued meanwhile
  name the new alias once admitted (`backend/ai/llm.py`).
* Going away also waits for the GPU to go quiet first, background work
  included, as a courtesy: nobody is waiting for the card, and a briefing
  interrupted call by call makes little progress. The courtesy ends after
  COURTESY_CAP_S (background calls can otherwise keep the lane from ever being
  quiet for QUIET_SECONDS); past it only an interactive call defers the swap.
* `applied='away'` is written only when closing the apps and entering the model
  both succeeded (or the model was already the away one, or none is configured). A failure (a game running under Steam, the lane busy, a
  missing preset, a model that will not load) is recorded in `last_error` and
  tried again after RETRY_BACKOFF_S (`retry_after`), never filed as done. That
  includes a model that was deliberately not switched (`ModelNotSwitched`):
  apps not closed, or a current model that is not the home preset of the away one. Coming home does not wait —
  somebody is back and wants their apps, and the swap is safe either way. A
  manual override never waits: it was asked for.
"""
import logging
import time
from typing import Protocol

from backend.away import presence as presence_mod
from backend.away import profile
from backend.away.desktop import DesktopError

logger = logging.getLogger(__name__)

MAX_REOPEN_TRIES = 3
# How long the chat must have been silent before the model may be swapped.
QUIET_SECONDS = 120
# How long a swap waits for a reply being streamed before giving up this tick.
HOLD_TIMEOUT_S = 120
# The courtesy wait for a quiet GPU ends here (counted from the moment the phone
# had been away long enough). Background calls (llm_jobs, email, research) can
# keep the lane from ever being quiet for QUIET_SECONDS; they are handed back by
# the swap anyway (their jobs stay pending), so after this only an interactive
# call, which nothing can hand back, still defers it.
COURTESY_CAP_S = 30 * 60
# A failed attempt to go away is not tried again for this long: a model that
# will not load must not be loaded once a minute.
RETRY_BACKOFF_S = 5 * 60


AWAY_SUFFIX = '-away'


class Desktop(Protocol):
    available: bool
    """Whether this can see windows at all, so that "nothing open" means it."""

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
    def stop_waiting():
        # The minutes away must be in a row, and seen: any gap starts them over.
        if st['pending_since'] is not None:
            profile.save_state(db, pending_since=None)

    if not cfg['enabled']:
        stop_waiting()
        return 'home', 'the away profile is switched off'
    if cfg['mode'] in ('home', 'away'):
        stop_waiting()
        return cfg['mode'], f"held {cfg['mode']} by hand"
    seen = read_presence(db, now)
    if seen.state == 'home':
        stop_waiting()
        return 'home', seen.reason
    if seen.state == 'unknown':
        stop_waiting()
        return None, f'holding: {seen.reason}'
    if st['applied'] == 'away':
        return 'away', seen.reason
    since = st['pending_since']
    if since is None:
        since = now
        profile.save_state(db, pending_since=now)
    waited = now - since
    if waited >= cfg['afterMinutes'] * 60:
        return 'away', seen.reason
    return None, f"away for {waited // 60} of {cfg['afterMinutes']} minutes"


def _may_swap(cfg, st, now, seams) -> bool:
    """Auto waits for the GPU to be quiet, as a courtesy, but only up to
    COURTESY_CAP_S: past it, only an interactive call (still in flight, or one
    finished within QUIET_SECONDS) holds it off. A manual override never waits."""
    if cfg['mode'] != 'auto' or seams['is_quiet']():
        return True
    since = st['pending_since']
    return (since is not None and now - since - cfg['afterMinutes'] * 60 >= COURTESY_CAP_S
            and seams['is_idle']())


def _go_away(db, cfg, st, now, desktop, seams) -> list[str] | None:
    """Close the apps, then swap the model. None when the GPU got busy while
    the windows were closing: `applied` has not moved, so the next tick picks
    up from here. `applied` moves only when nothing went wrong: a failure is
    recorded, backed off, and tried again, never filed as done."""
    errors: list[str] = []
    cleared = False
    if cfg['closeApps']:
        try:
            fresh = desktop.snapshot()
            known = {e['name'] for e in st['snapshot']}
            merged = st['snapshot'] + [e for e in fresh if e['name'] not in known]
            profile.save_state(db, snapshot=merged)
            desktop.close(fresh)
            cleared = desktop.available
        except Exception as e:
            logger.warning('away profile: closing apps failed: %s', e, exc_info=not isinstance(e, DesktopError))
            errors.append(f'closing apps: {e}')
    if not _may_swap(cfg, st, now, seams):
        return None
    try:
        _enter_model(db, cfg['awayModel'], cleared, seams)
    except Exception as e:
        logger.exception('away profile: switching the model failed')
        errors.append(f'switching the model: {e}')
    if errors:
        profile.save_state(db, last_error='; '.join(errors), retry_after=now + RETRY_BACKOFF_S)
        return errors
    profile.save_state(db, applied='away', applied_at=now, pending_since=None, last_error=None,
                       retry_after=None)
    return errors


class ModelNotSwitched(RuntimeError):
    """The away model was wanted and could not be entered, for a reason that is
    not a failure of the swap itself. `_go_away` records it, leaves `applied`
    at home and backs off, so the profile never claims a swap that did not
    happen."""


def _enter_model(db, target: str, cleared: bool, seams) -> None:
    """Every outcome is explicit: it returns only when the machine is on `target`
    (or no model was asked for), and raises `ModelNotSwitched` otherwise.

    * no away model configured: nothing to do, which is not a failure;
    * already on `target`: nothing to swap;
    * apps not closed (`closeApps` off, or a desktop that cannot be seen): the
      bigger batch does not fit beside them, and Settings says the model
      changes only if they were closed, so it is not tried;
    * the current model is not the one `target` is the away version of: the
      user chose another model, and the router may not load this one.
    """
    current = seams['get_model']()
    if not target or target == current:
        return
    if not cleared:
        logger.info('away profile: keeping %s, the apps were not closed', current)
        raise ModelNotSwitched(f'kept {current}: the apps were not closed, and {target} does not fit beside them')
    if target.endswith(AWAY_SUFFIX) and current != target.removesuffix(AWAY_SUFFIX):
        logger.info('away profile: keeping %s, %s is not its away preset', current, target)
        raise ModelNotSwitched(f'kept {current}: {target} is the away version of '
                               f'{target.removesuffix(AWAY_SUFFIX)}, not of {current}')
    with seams['hold_gpu']('away profile: switching to ' + target):
        seams['check_model'](target)
        profile.save_state(db, home_model=current, applied_model=target)
        seams['switch_model'](target)
        try:
            # Again, now the lane is ours: a pause that landed while the hold
            # was being waited for has already unloaded, and a load now would
            # refill the card it freed.
            seams['check_model'](target)
            seams['load_model'](target)
        except Exception:
            # Only if nobody picked another one while it was loading.
            if seams['get_model']() == target:
                seams['switch_model'](current)
            profile.save_state(db, home_model=None, applied_model=None)
            raise


def _restore_model(db, st, seams) -> None:
    """Put the remembered alias back, and forget it only once that worked."""
    if st['home_model'] and st['applied_model'] and seams['get_model']() == st['applied_model']:
        with seams['hold_gpu']('away profile: switching back to ' + st['home_model']):
            if seams['get_model']() == st['applied_model']:
                seams['switch_model'](st['home_model'])
    if st['home_model'] or st['applied_model']:
        profile.save_state(db, home_model=None, applied_model=None)


def _go_home(db, st, now, desktop, seams) -> list[str]:
    errors: list[str] = []
    try:
        _restore_model(db, st, seams)
    except Exception as e:
        logger.exception('away profile: restoring the model failed')
        errors.append(f'restoring the model: {e}')
    remaining = _reopen(st['snapshot'], desktop, errors)
    profile.save_state(db, applied='home', applied_at=now, pending_since=None,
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
    """Nothing running or queued on the GPU, of either priority, and nothing
    finished there in the last QUIET_SECONDS."""
    from backend.ai import service
    return service.quiet_seconds() >= QUIET_SECONDS


def gpu_idle() -> bool:
    """No interactive call running, queued or finished in the last QUIET_SECONDS."""
    from backend.ai import service
    return service.idle_seconds() >= QUIET_SECONDS


def _unfinished(st: dict) -> bool:
    """Home, but with an app or the model still to put back."""
    return bool(st['snapshot'] or st['home_model'])


def hold_gpu(label: str):
    """The GPU lane to ourselves while the model is swapped (see the module doc)."""
    from backend.ai import service
    return service.exclusive(lane=service.GPU, label=label, timeout=HOLD_TIMEOUT_S)


def tick(db, now: int | None = None, *, desktop: Desktop, switch_model, get_model,
         check_model=lambda alias: None, load_model=lambda alias: None,
         read_presence=presence_mod.read, is_quiet=gpu_quiet, is_idle=gpu_idle,
         hold_gpu=hold_gpu) -> dict:
    """`check_model` raises if the alias cannot be used now; `load_model` blocks
    until the router has it loaded, and raises if it does not load; `hold_gpu`
    is a context manager that keeps every other call off the GPU lane, raising
    if it cannot have it in time."""
    now = int(time.time() if now is None else now)
    cfg = profile.settings(db)
    st = profile.state(db)
    want, why = _want(db, cfg, st, read_presence, now)
    st = profile.state(db)
    seams = {'switch_model': switch_model, 'get_model': get_model, 'check_model': check_model,
             'load_model': load_model, 'is_quiet': is_quiet, 'is_idle': is_idle,
             'hold_gpu': hold_gpu}
    deferred = {'action': 'deferred', 'applied': st['applied'],
                'reason': f'{why}; waiting for the GPU to go quiet', 'errors': []}
    if want == 'away' and st['applied'] != 'away':
        # A manual 'away' was asked for and acts at once; only the automatic
        # path waits out a failed attempt.
        if cfg['mode'] != 'away' and st['retry_after'] and now < st['retry_after']:
            return {'action': 'backoff', 'applied': st['applied'], 'errors': [],
                    'reason': f"{why}; the last attempt failed, waiting to retry"}
        if cfg['mode'] == 'auto' and not _may_swap(cfg, st, now, seams):
            return deferred
        errors = _go_away(db, cfg, st, now, desktop, seams)
        if errors is None:
            return deferred
        action = 'went_away' if not errors else 'away_failed'
    elif want == 'home' and st['applied'] != 'home':
        errors = _go_home(db, st, now, desktop, seams)
        action = 'went_home'
    elif want == 'home' and _unfinished(st):
        # Home already, but not everything has come back yet: finish the job.
        errors = _go_home(db, st, st['applied_at'] or now, desktop, seams)
        if not errors and st['last_error']:
            profile.save_state(db, last_error=st['last_error'])
        action = 'retried'
    else:
        errors, action = [], 'none'
    if action != 'none':
        logger.info('away profile: %s (%s)%s', action, why, f' errors={errors}' if errors else '')
    return {'action': action, 'applied': profile.state(db)['applied'], 'reason': why, 'errors': errors}
