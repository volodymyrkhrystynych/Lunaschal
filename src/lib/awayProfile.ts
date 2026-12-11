import type { AwayStatus } from '@/hooks/api';

/** "12 min ago", "3 h ago" — `at` is unix seconds, `now` is too. */
export function relativeTime(at: number | null, now: number): string {
  if (at == null) return 'unknown';
  const secs = Math.max(0, Math.floor(now - at));
  if (secs < 60) return 'just now';
  const mins = Math.floor(secs / 60);
  if (mins < 60) return `${mins} min ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.floor(hours / 24)} d ago`;
}

/** The profile the machine is in now, e.g. "Away since 12 min ago". */
export function profileSummary(state: AwayStatus['state'], now: number) {
  const name = state.applied === 'away' ? 'Away' : 'Home';
  if (state.appliedAt == null) return name;
  return `${name} since ${relativeTime(state.appliedAt, now)}`;
}

/** What the phone looks like right now. */
export function presenceSummary(presence: AwayStatus['presence']): string {
  const label =
    presence.state === 'home'
      ? 'At home'
      : presence.state === 'away'
        ? 'Away from home'
        : 'Unknown';
  return presence.reason ? `${label} (${presence.reason})` : label;
}

/** Parse the minutes box; null unless it is a whole number in 1..1440. */
export function parseMinutes(text: string): number | null {
  if (!/^\d+$/.test(text.trim())) return null;
  const n = Number(text);
  return n >= 1 && n <= 1440 ? n : null;
}
