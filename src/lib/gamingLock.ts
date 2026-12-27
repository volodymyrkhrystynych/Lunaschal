import type {
  GamingExerciseItem,
  GamingSession,
  GamingStatus,
} from '../hooks/api';

/** Monday first, matching the server's Python weekdays (0 = Monday). */
export const WEEKDAY_LABELS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/** Shortest override reason; the server enforces the same. */
export const MIN_OVERRIDE_REASON = 10;

function clock(unix: number): string {
  const d = new Date(unix * 1000);
  return `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

/** "1 h 20 m". Mirrors `GamingSession.duration` in the iOS core. */
export function duration(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h === 0) return `${m} m`;
  return m === 0 ? `${h} h` : `${h} h ${m} m`;
}

/** Time left and the stop time, or why it ended. Mirrors
 *  `GamingSession.summary` in the iOS core. */
export function sessionSummary(s: GamingSession): string {
  if (s.over)
    return s.overReason === 'stop'
      ? `Stopped at ${s.stopAt ?? 'the stop time'}`
      : `Game time used up (${duration(s.budgetMinutes)})`;
  return `${duration(s.remainingMinutes)} left${s.stopAt ? ` · stop at ${s.stopAt}` : ''}`;
}

/** Where today stands, in one line. Mirrors `GamingStatus.summary` in the
 *  iOS core word for word. */
export function gamingSummary(s: GamingStatus): string {
  if (!s.settings.enabled) return 'Off';
  if (!s.applies) return 'Games are open';
  if (s.session?.over) return sessionSummary(s.session);
  if (s.locked) {
    if (s.workday === false)
      return 'Locked until you tell the chat you want to play';
    return `Locked until you tell the chat you're done with work${s.workEnd ? ` (work ends ${s.workEnd})` : ''}`;
  }
  if (s.session) return sessionSummary(s.session);
  let text =
    s.method === 'override'
      ? 'Unlocked without the review'
      : s.method === 'start'
        ? 'Unlocked'
        : 'Unlocked after the review';
  if (s.unlockedAt != null) text += ` at ${clock(s.unlockedAt)}`;
  if (s.workEnd) text += ` · work ended ${s.workEnd}`;
  return text;
}

/** "Squat 12/20". Reps past the target show ("Push up 14/10"): more is
 *  better. Mirrors `GamingExerciseItem.line` in the iOS core. */
export function exerciseLine(i: GamingExerciseItem): string {
  return `${i.label} ${i.done}/${i.target}`;
}

/** The reps a card's box sends when ticked: only what is missing to reach the
 *  target, on top of what the card already logged. Reps from the workout log
 *  count toward the target rather than being logged again, so a tick never
 *  makes `done` (and the next target) overshoot. The server takes the number
 *  as what the card logged in all. Mirrors `GamingExerciseItem.tickReps`. */
export function exerciseTickReps(i: GamingExerciseItem): number {
  return (i.logged ?? 0) + Math.max(0, i.target - i.done);
}

/** What tapping the box sends, matching what it shows: an open box ticks,
 *  a ticked one takes back what the card logged (0), and null when it can do
 *  neither (ticked by the workout log alone). Mirrors
 *  `GamingExerciseItem.boxReps` in the iOS core. */
export function exerciseBoxReps(i: GamingExerciseItem): number | null {
  if (!i.met) return exerciseTickReps(i);
  return i.logged != null ? 0 : null;
}

/** A typed rep count, or null when it isn't one (blank, negative, letters,
 *  over 1000). Mirrors `GamingExerciseItem.reps(from:)` in the iOS core. */
export function parseReps(text: string): number | null {
  const trimmed = text.trim();
  if (!/^\d+$/.test(trimmed)) return null;
  const value = Number(trimmed);
  return value <= 1000 ? value : null;
}

/** How a typed number compares with what counts (80% of the target).
 *  Mirrors `GamingExerciseItem.hint` in the iOS core, word for word. */
export function exerciseRepsHint(
  reps: number,
  target: number,
  needed: number
): string {
  if (reps >= target)
    return reps > target
      ? `${reps - target} over the target`
      : 'Right on target';
  if (reps >= needed) return `Counts — ${needed} of ${target} is enough`;
  return `${needed - reps} short — ${needed} of ${target} counts`;
}

export function acceptableReason(reason: string): boolean {
  return reason.trim().length >= MIN_OVERRIDE_REASON;
}

/** `days` with `day` switched on or off, sorted. */
export function toggleDay(days: number[], day: number): number[] {
  return (
    days.includes(day) ? days.filter(d => d !== day) : [...days, day]
  ).sort((a, b) => a - b);
}

/** "2 of 3 skip points left this week". Mirrors `GamingCardSkips.line` in
 *  the iOS core, word for word. */
export function skipsLine(s: { left: number; allowance: number }): string {
  if (s.allowance === 0) return 'No skip points this week';
  return `${s.left} of ${s.allowance} skip point${s.allowance === 1 ? '' : 's'} left this week`;
}
