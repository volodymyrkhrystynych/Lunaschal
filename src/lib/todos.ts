import { localDayKey } from './dates';

// Days-before-due threshold for a periodic todo: 10% of its interval, rounded
// up, minimum 1 day. Month treated as ~30 days — this only declutters the list,
// so an approximation is fine.
const DAYS_PER_UNIT: Record<string, number> = { day: 1, week: 7, month: 30 };

// Local midnight of `now`'s 4am-anchored logical day (src/lib/dates.ts) — the
// due date itself is already a plain calendar-date label with no time
// component, so only the "now" side of a day comparison needs the rollover
// shift.
const rolledToday = (now: Date): Date => {
  const [y, m, d] = localDayKey(now).split('-').map(Number);
  return new Date(y, m - 1, d);
};

// A repeating todo whose due date is still far off just clutters the active
// list. Hide it until it comes within ~10% of its repeat interval of the due
// date; always show it once past due (or due today) or if it has no due date.
// `now` is injectable for tests, matching formatDue/formatCompletedAt.
export function isFarOffPeriodic(
  t: {
    due?: string | null;
    repeatInterval?: number | null;
    repeatUnit?: string | null;
  },
  now: Date = new Date()
): boolean {
  if (!t.repeatInterval || !t.repeatUnit || !t.due) return false;
  const d = new Date(t.due);
  if (isNaN(d.getTime())) return false;

  const intervalDays = t.repeatInterval * (DAYS_PER_UNIT[t.repeatUnit] ?? 1);
  const threshold = Math.max(1, Math.ceil(intervalDays * 0.1));

  // Whole-day gap between local calendar days (same notion as formatDue's
  // dayKey), so "due today" and overdue are never hidden.
  const startOfDay = (x: Date) =>
    new Date(x.getFullYear(), x.getMonth(), x.getDate());
  const daysUntil = Math.round(
    (startOfDay(d).getTime() - rolledToday(now).getTime()) / 86_400_000
  );
  return daysUntil > threshold;
}

// Split todos into the active list and the completed archive.
// Active todos with a due date come first, soonest due on top; the rest keep
// their creation order (sort is stable), so new due-less todos still append
// at the bottom. Far-off periodic todos are hidden from the active list (see
// isFarOffPeriodic). Completed todos are ordered most-recently-finished first;
// ISO timestamps compare correctly as strings, and legacy rows without a
// completedAt sink to the bottom.
export function partitionTodos<
  T extends {
    done: boolean;
    completedAt: string | null;
    due?: string | null;
    repeatInterval?: number | null;
    repeatUnit?: string | null;
    priority?: number | null;
  },
>(todos: T[], now: Date = new Date()): { active: T[]; completed: T[] } {
  const active = todos
    .filter(t => !t.done && !isFarOffPeriodic(t, now))
    .sort((a, b) => {
      // Primary: due date (soonest first, undated last). Secondary: priority
      // (higher = more important, first). Sort is stable, so equal-priority
      // items keep their incoming (creation) order.
      if (a.due && b.due) {
        const byDue = a.due.localeCompare(b.due);
        if (byDue !== 0) return byDue;
      } else if (a.due || b.due) {
        return a.due ? -1 : 1;
      }
      return (b.priority ?? 3) - (a.priority ?? 3);
    });
  const completed = todos
    .filter(t => t.done)
    .sort((a, b) => (b.completedAt ?? '').localeCompare(a.completedAt ?? ''));
  return { active, completed };
}

// Bucket todos by their list; unknown/legacy values land in 'todo' so a bad
// value can never make an item invisible. That's what catches the retired
// 'chores' list too — the rows were migrated server-side, but one queued offline
// while the old build was open still arrives naming it.
export function groupTodosByList<T extends { list: string }>(
  todos: T[]
): Record<'todo' | 'archive', T[]> {
  const buckets: Record<'todo' | 'archive', T[]> = {
    todo: [],
    archive: [],
  };
  for (const t of todos) {
    if (t.list === 'archive') buckets.archive.push(t);
    else buckets.todo.push(t);
  }
  return buckets;
}

// "Jul 24" (year appended outside the current year). Overdue compares local
// calendar dates, not raw timestamps, so "due today" is never overdue.
export function formatDue(
  iso: string | null,
  now: Date = new Date()
): { label: string; overdue: boolean } | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (isNaN(d.getTime())) return null;
  const label = d.toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
  });
  const dayKey = (x: Date) =>
    x.getFullYear() * 10000 + x.getMonth() * 100 + x.getDate();
  return { label, overdue: dayKey(d) < dayKey(rolledToday(now)) };
}

// Priority is 1 (very unimportant) … 5 (very important); 3 is neutral. The row
// shows a colored flag only when priority differs from neutral. Returns null
// for the neutral case so callers can skip rendering.
// Exported because the todo form and the chat's confirm card both build a
// priority select from it. The words are the point — a bare 1-5 asks the user
// to remember which end is urgent, so neither picker renders the number alone.
export const PRIORITY_LABELS: Record<number, string> = {
  1: 'Very unimportant',
  2: 'Unimportant',
  3: 'Normal',
  4: 'Important',
  5: 'Very important',
};

export function priorityFlag(
  priority: number | null | undefined
): { label: string; title: string; className: string } | null {
  const p = priority ?? 3;
  if (p === 3) return null;
  const className =
    p === 5
      ? 'text-red-400'
      : p === 4
        ? 'text-amber-400'
        : p === 2
          ? 'text-sky-400'
          : 'text-[var(--color-text-muted)]';
  return {
    label: `P${p}`,
    title: PRIORITY_LABELS[p] ?? `Priority ${p}`,
    className,
  };
}

// "every day", "every 2 weeks", "every 3 months".
export function repeatLabel(
  interval: number | null,
  unit: string | null
): string {
  if (!interval || !unit) return '';
  return interval === 1 ? `every ${unit}` : `every ${interval} ${unit}s`;
}

// 'YYYY-MM-DD' from a date input -> unix seconds at local noon. Noon keeps the
// calendar date stable through the backend's UTC ISO round-trip for any
// timezone within ±11 hours.
export function dueInputToUnix(dateStr: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr);
  if (!m) return null;
  const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12, 0, 0);
  if (isNaN(d.getTime())) return null;
  return Math.floor(d.getTime() / 1000);
}

// ISO due string -> local 'YYYY-MM-DD' for prefilling an <input type="date">.
export function dueIsoToInput(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  const pad = (n: number) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// "Jul 8, 9:46 PM" within the current year, "Jul 8, 2025, 9:46 PM" otherwise.
// `now` is injectable for tests.
export function formatCompletedAt(
  iso: string | null,
  now: Date = new Date()
): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (isNaN(d.getTime())) return '';
  return d.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    ...(d.getFullYear() === now.getFullYear() ? {} : { year: 'numeric' }),
    hour: 'numeric',
    minute: '2-digit',
  });
}

/** The minute steps an estimate can take; the assistant's own
 *  (backend/ai/todo_assessment.py's MINUTES). */
export const ESTIMATE_STEPS = [5, 10, 15, 30, 60, 120, 240];

/** "~15 m", "~2 h", "~1 h 30 m". */
export function estimateLabel(minutes: number): string {
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  if (h === 0) return `~${m} m`;
  return m === 0 ? `~${h} h` : `~${h} h ${m} m`;
}
