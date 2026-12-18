import { describe, expect, it } from 'vitest';
import {
  dayLabel,
  formatDuration,
  groupByDay,
  syncLine,
  type WatchedVideo,
} from './youtubeHistory';

const NOW = new Date(2026, 11, 17, 15, 0);
const video = (videoId: string, watchedDay: string): WatchedVideo => ({
  id: videoId,
  videoId,
  url: `https://www.youtube.com/watch?v=${videoId}`,
  thumbnailUrl: '',
  title: videoId,
  channel: null,
  durationSeconds: null,
  progress: null,
  watchedDay,
  journaled: false,
  journalEntryId: null,
});

it('formats lengths', () => {
  expect(formatDuration(19)).toBe('0:19');
  expect(formatDuration(754)).toBe('12:34');
  expect(formatDuration(3723)).toBe('1:02:03');
  expect(formatDuration(null)).toBe('');
});

describe('dayLabel', () => {
  it('names today and yesterday', () => {
    expect(dayLabel('2026-12-17', NOW)).toBe('Today');
    expect(dayLabel('2026-12-16', NOW)).toBe('Yesterday');
  });
  it('spells out other days, with the year only when it is not this one', () => {
    expect(dayLabel('2026-12-10', NOW)).toBe('Thu, Dec 10');
    expect(dayLabel('2025-12-10', NOW)).toBe('Wed, Dec 10, 2025');
  });
});

it('groups consecutive days', () => {
  const groups = groupByDay([
    video('a', '2026-12-17'),
    video('b', '2026-12-17'),
    video('c', '2026-12-16'),
  ]);
  expect(groups.map(g => [g.day, g.items.length])).toEqual([
    ['2026-12-17', 2],
    ['2026-12-16', 1],
  ]);
});

it('says how fresh the sync is', () => {
  const now = 1_000_000;
  expect(syncLine(null, now)).toBe('Not synced yet');
  expect(syncLine(now - 10, now)).toBe('Synced just now');
  expect(syncLine(now - 600, now)).toBe('Synced 10 min ago');
  expect(syncLine(now - 3 * 3600, now)).toBe('Synced 3 h ago');
  expect(syncLine(now - 5 * 86400, now)).toBe('Synced 5 days ago');
});
