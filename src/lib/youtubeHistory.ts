/** Pure helpers for the YouTube watch-history list. */

export interface WatchedVideo {
  id: string;
  videoId: string;
  url: string;
  thumbnailUrl: string;
  title: string;
  channel: string | null;
  durationSeconds: number | null;
  progress: number | null;
  watchedDay: string;
  journaled: boolean;
  journalEntryId: string | null;
}

export interface WatchedHistory {
  items: WatchedVideo[];
  hasMore: boolean;
  total: number;
  lastSyncAt: number | null;
}

/** "12:34" or "1:02:03"; empty for an unknown length. */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null || seconds < 0) return '';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const ss = String(s).padStart(2, '0');
  return h > 0 ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`;
}

function isoOf(date: Date): string {
  const p = (n: number) => String(n).padStart(2, '0');
  return `${date.getFullYear()}-${p(date.getMonth() + 1)}-${p(date.getDate())}`;
}

/** "Today", "Yesterday", else "Mon, Dec 7" (with the year when not this one). */
export function dayLabel(day: string, now: Date = new Date()): string {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const yesterday = new Date(today);
  yesterday.setDate(yesterday.getDate() - 1);
  if (day === isoOf(today)) return 'Today';
  if (day === isoOf(yesterday)) return 'Yesterday';
  const [y, m, d] = day.split('-').map(Number);
  const date = new Date(y, m - 1, d);
  return date.toLocaleDateString('en-US', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    ...(y !== now.getFullYear() ? { year: 'numeric' } : {}),
  });
}

/** Consecutive items sharing a day, in the order given (already newest first). */
export function groupByDay(
  items: WatchedVideo[]
): { day: string; items: WatchedVideo[] }[] {
  const groups: { day: string; items: WatchedVideo[] }[] = [];
  for (const item of items) {
    const last = groups[groups.length - 1];
    if (last && last.day === item.watchedDay) last.items.push(item);
    else groups.push({ day: item.watchedDay, items: [item] });
  }
  return groups;
}

/** "3 min ago" style line for the last time the extension synced. */
export function syncLine(
  lastSyncAt: number | null,
  nowSeconds: number = Math.floor(Date.now() / 1000)
): string {
  if (!lastSyncAt) return 'Not synced yet';
  const minutes = Math.max(0, Math.round((nowSeconds - lastSyncAt) / 60));
  if (minutes < 1) return 'Synced just now';
  if (minutes < 60) return `Synced ${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 48) return `Synced ${hours} h ago`;
  return `Synced ${Math.round(hours / 24)} days ago`;
}
