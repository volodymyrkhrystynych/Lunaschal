import { describe, it, expect } from 'vitest';
import { buildFeed, type FeedItem } from './journalFeed';
import type {
  JournalEntry,
  Transcription,
  DatedConversation,
  JournalPaper,
  FoodJournalItem,
  TaskEvent,
  JournalNewspaper,
  JournalStudySource,
  JournalLocationDay,
  SpendingEntry,
} from '../hooks/api';

function entry(id: string, createdAt: string): JournalEntry {
  return {
    id,
    createdAt,
    content: `entry ${id}`,
    rawContent: null,
    title: null,
    tags: null,
    curatedTags: [],
    updatedAt: createdAt,
  };
}

function transcription(id: string, createdAt: string): Transcription {
  return {
    id,
    createdAt,
    text: `transcription ${id}`,
    source: 'paste',
    app: null,
    detail: null,
  };
}

function conversation(id: string, updatedAt: string): DatedConversation {
  return {
    id,
    title: `chat ${id}`,
    dayKey: updatedAt.slice(0, 10),
    mode: 'chat',
    messageCount: 4,
    createdAt: updatedAt,
    updatedAt,
  };
}

function paper(id: string, archivedAt: string): JournalPaper {
  return {
    id,
    title: `paper ${id}`,
    journalDate: archivedAt.slice(0, 10),
    archivedAt,
    pages: [{ id: `${id}-p0`, imageUrl: `/img/${id}` }],
  };
}

function food(id: string, createdAt: string): FoodJournalItem {
  return {
    id,
    dish: `dish ${id}`,
    place: null,
    rating: 4,
    notes: null,
    latitude: null,
    longitude: null,
    createdAt,
    recipe: null,
    media: [],
  };
}

function taskEvent(
  id: string,
  createdAt: string,
  kind: TaskEvent['kind'] = 'todo_completed'
): TaskEvent {
  return {
    id,
    kind,
    title: `task ${id}`,
    refId: null,
    taskList: 'todo',
    detail: null,
    createdAt,
  };
}

// The feed has no id of its own — one issue per date is the whole table's
// unique key, so the date is the id.
function newspaper(date: string, archivedAt: string): JournalNewspaper {
  return {
    date,
    archivedAt,
    byteSize: 1000,
    pageCount: 40,
    markedPages: 3,
    pdfUrl: `/api/newspapers/issues/${date}/pdf`,
  };
}

function study(id: string, archivedAt: string): JournalStudySource {
  return {
    id,
    title: `study ${id}`,
    kind: 'youtube',
    sourceUrl: `https://example.com/${id}`,
    durationSeconds: 600,
    journalDate: archivedAt.slice(0, 10),
    archivedAt,
    fileUrl: `/api/study/sources/${id}/file`,
    pages: [{ id: `${id}-p0`, imageUrl: `/img/${id}` }],
    notePath: `study/${id}.md`,
    note: `notes for ${id}`,
    noteTruncated: false,
  };
}

function locationDay(date: string, archivedAt: string): JournalLocationDay {
  return {
    date,
    archivedAt,
    pointCount: 120,
    placeCount: 2,
    entryCount: 1,
    imageUrl: `/api/location/days/${date}/map.png?v=abc`,
  };
}

function purchase(id: string, createdAt: string): SpendingEntry {
  return {
    id,
    date: createdAt.slice(0, 10),
    category: 'Coffee',
    merchant: null,
    amountCents: 450,
    rawContent: null,
    notes: null,
    latitude: null,
    longitude: null,
    reading: false,
    media: [],
    createdAt,
    updatedAt: createdAt,
  };
}

function idOf(i: FeedItem): string {
  if (i.kind === 'location') return `map-${i.location.date}`;
  if (i.kind === 'timelapse') return `video-${i.timelapse.month}`;
  if (i.kind === 'spending') return i.spending.id;
  if (i.kind === 'entry') return i.entry.id;
  if (i.kind === 'study') return i.study.id;
  if (i.kind === 'transcription') return i.transcription.id;
  if (i.kind === 'paper') return i.paper.id;
  if (i.kind === 'food') return i.food.id;
  if (i.kind === 'taskEvent') return i.taskEvent.id;
  if (i.kind === 'newspaper') return i.newspaper.date;
  return i.conversation.id;
}

describe('buildFeed', () => {
  it('returns an empty feed for empty inputs', () => {
    expect(buildFeed([], [])).toEqual([]);
  });

  it('passes through entries only, preserving order and index', () => {
    const entries = [
      entry('a', '2026-07-08T12:00:00'),
      entry('b', '2026-07-07T12:00:00'),
    ];
    const feed = buildFeed(entries, []);
    expect(feed).toEqual([
      { kind: 'entry', entry: entries[0], entryIndex: 0 },
      { kind: 'entry', entry: entries[1], entryIndex: 1 },
    ]);
  });

  it('passes through transcriptions only', () => {
    const ts = [
      transcription('t1', '2026-07-08T12:00:00'),
      transcription('t2', '2026-07-07T12:00:00'),
    ];
    const feed = buildFeed([], ts);
    expect(feed.map(i => i.kind)).toEqual(['transcription', 'transcription']);
  });

  it('interleaves by createdAt descending', () => {
    const entries = [
      entry('e1', '2026-07-08T12:00:00'),
      entry('e2', '2026-07-06T12:00:00'),
    ];
    const ts = [
      transcription('t1', '2026-07-07T12:00:00'),
      transcription('t2', '2026-07-05T12:00:00'),
    ];
    const feed = buildFeed(entries, ts);
    expect(feed.map(idOf)).toEqual(['e1', 't1', 'e2', 't2']);
  });

  it('preserves original entryIndex when transcriptions are interleaved', () => {
    const entries = [
      entry('e1', '2026-07-08T12:00:00'),
      entry('e2', '2026-07-06T12:00:00'),
    ];
    const ts = [transcription('t1', '2026-07-07T12:00:00')];
    const feed = buildFeed(entries, ts);
    const entryItems = feed.filter(i => i.kind === 'entry');
    expect(entryItems).toEqual([
      { kind: 'entry', entry: entries[0], entryIndex: 0 },
      { kind: 'entry', entry: entries[1], entryIndex: 1 },
    ]);
  });

  it('puts the entry first on an exact timestamp tie', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const ts = [transcription('t1', '2026-07-08T12:00:00')];
    const feed = buildFeed(entries, ts);
    expect(feed.map(i => i.kind)).toEqual(['entry', 'transcription']);
  });

  it('interleaves conversations by updatedAt among all three sources', () => {
    const entries = [
      entry('e1', '2026-07-08T12:00:00'),
      entry('e2', '2026-07-05T12:00:00'),
    ];
    const ts = [transcription('t1', '2026-07-06T12:00:00')];
    const convs = [
      conversation('c1', '2026-07-07T12:00:00'),
      conversation('c2', '2026-07-04T12:00:00'),
    ];
    const feed = buildFeed(entries, ts, convs);
    expect(feed.map(idOf)).toEqual(['e1', 'c1', 't1', 'e2', 'c2']);
  });

  it('keeps conversation items non-selectable (no entryIndex)', () => {
    const convs = [conversation('c1', '2026-07-07T12:00:00')];
    const feed = buildFeed([], [], convs);
    expect(feed).toEqual([{ kind: 'conversation', conversation: convs[0] }]);
    expect('entryIndex' in feed[0]).toBe(false);
  });

  it('preserves entryIndex when conversations interleave', () => {
    const entries = [
      entry('e1', '2026-07-08T12:00:00'),
      entry('e2', '2026-07-06T12:00:00'),
    ];
    const convs = [conversation('c1', '2026-07-07T12:00:00')];
    const feed = buildFeed(entries, [], convs);
    expect(feed.filter(i => i.kind === 'entry')).toEqual([
      { kind: 'entry', entry: entries[0], entryIndex: 0 },
      { kind: 'entry', entry: entries[1], entryIndex: 1 },
    ]);
  });

  it('lets entries win a tie against a conversation', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const convs = [conversation('c1', '2026-07-08T12:00:00')];
    const feed = buildFeed(entries, [], convs);
    expect(feed.map(i => i.kind)).toEqual(['entry', 'conversation']);
  });

  it('interleaves archived papers by archivedAt across all four sources', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const ts = [transcription('t1', '2026-07-06T12:00:00')];
    const convs = [conversation('c1', '2026-07-05T12:00:00')];
    const papers = [
      paper('p1', '2026-07-07T12:00:00'),
      paper('p2', '2026-07-04T12:00:00'),
    ];
    const feed = buildFeed(entries, ts, convs, papers);
    expect(feed.map(idOf)).toEqual(['e1', 'p1', 't1', 'c1', 'p2']);
  });

  it('keeps paper items non-selectable (no entryIndex)', () => {
    const papers = [paper('p1', '2026-07-07T12:00:00')];
    const feed = buildFeed([], [], [], papers);
    expect(feed).toEqual([{ kind: 'paper', paper: papers[0] }]);
    expect('entryIndex' in feed[0]).toBe(false);
  });

  it('interleaves food entries by createdAt across all five sources', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const ts = [transcription('t1', '2026-07-06T12:00:00')];
    const convs = [conversation('c1', '2026-07-05T12:00:00')];
    const papers = [paper('p1', '2026-07-04T12:00:00')];
    const foods = [
      food('f1', '2026-07-07T12:00:00'),
      food('f2', '2026-07-03T12:00:00'),
    ];
    const feed = buildFeed(entries, ts, convs, papers, foods);
    expect(feed.map(idOf)).toEqual(['e1', 'f1', 't1', 'c1', 'p1', 'f2']);
  });

  it('keeps food items non-selectable (no entryIndex)', () => {
    const foods = [food('f1', '2026-07-07T12:00:00')];
    const feed = buildFeed([], [], [], [], foods);
    expect(feed).toEqual([{ kind: 'food', food: foods[0] }]);
    expect('entryIndex' in feed[0]).toBe(false);
  });

  it('lets entries win a tie against a food entry', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const foods = [food('f1', '2026-07-08T12:00:00')];
    const feed = buildFeed(entries, [], [], [], foods);
    expect(feed.map(i => i.kind)).toEqual(['entry', 'food']);
  });

  it('interleaves task events by createdAt across all six sources', () => {
    const entries = [
      entry('e1', '2026-07-08T12:00:00'),
      entry('e2', '2026-07-04T12:00:00'),
    ];
    const events = [
      taskEvent('k1', '2026-07-07T12:00:00'),
      taskEvent('k2', '2026-07-03T12:00:00', 'task_deleted'),
    ];
    const feed = buildFeed(entries, [], [], [], [], events);
    expect(feed.map(idOf)).toEqual(['e1', 'k1', 'e2', 'k2']);
  });

  it('keeps task-event items non-selectable (no entryIndex)', () => {
    const events = [taskEvent('k1', '2026-07-07T12:00:00')];
    const feed = buildFeed([], [], [], [], [], events);
    expect(feed).toEqual([{ kind: 'taskEvent', taskEvent: events[0] }]);
  });

  it('lets entries win a tie against a task event', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const events = [taskEvent('k1', '2026-07-08T12:00:00')];
    const feed = buildFeed(entries, [], [], [], [], events);
    expect(feed.map(i => i.kind)).toEqual(['entry', 'taskEvent']);
  });

  it('interleaves newspapers by archivedAt across all seven sources', () => {
    const entries = [
      entry('e1', '2026-07-08T12:00:00'),
      entry('e2', '2026-07-04T12:00:00'),
    ];
    const papers = [
      newspaper('2026-07-07', '2026-07-07T06:00:00'),
      newspaper('2026-07-03', '2026-07-03T06:00:00'),
    ];
    const feed = buildFeed(entries, [], [], [], [], [], papers);
    expect(feed.map(idOf)).toEqual(['e1', '2026-07-07', 'e2', '2026-07-03']);
  });

  it('keeps newspaper items non-selectable (no entryIndex)', () => {
    const papers = [newspaper('2026-07-07', '2026-07-07T06:00:00')];
    const feed = buildFeed([], [], [], [], [], [], papers);
    expect(feed).toEqual([{ kind: 'newspaper', newspaper: papers[0] }]);
  });

  it('lets entries win a tie against a newspaper', () => {
    const entries = [entry('e1', '2026-07-08T12:00:00')];
    const papers = [newspaper('2026-07-08', '2026-07-08T12:00:00')];
    const feed = buildFeed(entries, [], [], [], [], [], papers);
    expect(feed.map(i => i.kind)).toEqual(['entry', 'newspaper']);
  });

  it('orders every source against every other in one pass', () => {
    const feed = buildFeed(
      [entry('e1', '2026-07-08T09:00:00')],
      [transcription('t1', '2026-07-08T08:00:00')],
      [conversation('c1', '2026-07-08T07:00:00')],
      [paper('p1', '2026-07-08T06:00:00')],
      [food('f1', '2026-07-08T05:00:00')],
      [taskEvent('k1', '2026-07-08T04:00:00')],
      [newspaper('2026-07-08', '2026-07-08T03:00:00')],
      [study('s1', '2026-07-08T02:00:00')]
    );
    expect(feed.map(idOf)).toEqual([
      'e1',
      't1',
      'c1',
      'p1',
      'f1',
      'k1',
      '2026-07-08',
      's1',
    ]);
  });

  it('interleaves filed study sources by archivedAt like every other kind', () => {
    const feed = buildFeed(
      [entry('e1', '2026-07-08T20:00:00')],
      [],
      [],
      [paper('p1', '2026-07-08T10:00:00')],
      [],
      [],
      [],
      [study('s1', '2026-07-08T16:00:00'), study('s2', '2026-07-08T06:00:00')]
    );
    expect(feed.map(idOf)).toEqual(['e1', 's1', 'p1', 's2']);
  });

  it('keeps study items non-selectable (no entryIndex)', () => {
    const feed = buildFeed(
      [],
      [],
      [],
      [],
      [],
      [],
      [],
      [study('s1', '2026-07-08T16:00:00')]
    );
    expect(feed).toHaveLength(1);
    expect(feed[0]).not.toHaveProperty('entryIndex');
  });

  it('lets an entry win an exact timestamp tie against a study source', () => {
    const feed = buildFeed(
      [entry('e1', '2026-07-08T12:00:00')],
      [],
      [],
      [],
      [],
      [],
      [],
      [study('s1', '2026-07-08T12:00:00')]
    );
    expect(feed.map(idOf)).toEqual(['e1', 's1']);
  });

  it("puts a day's map card above that day's last entry, non-selectable", () => {
    const entries = [
      entry('e1', '2026-07-08T21:00:00'),
      entry('e2', '2026-07-07T09:00:00'),
    ];
    // archivedAt is the last second of each 4am day, as the server sends it.
    const days = [
      locationDay('2026-07-07', '2026-07-08T03:59:59'),
      locationDay('2026-07-06', '2026-07-07T03:59:59'),
    ];
    const feed = buildFeed(entries, [], [], [], [], [], [], [], days);
    expect(feed.map(idOf)).toEqual([
      'e1',
      'map-2026-07-07',
      'e2',
      'map-2026-07-06',
    ]);
    expect(feed[1]).toEqual({ kind: 'location', location: days[0] });
  });

  it('interleaves purchases by when they were made, non-selectable', () => {
    const entries = [
      entry('e1', '2026-07-08T21:00:00'),
      entry('e2', '2026-07-08T09:00:00'),
    ];
    const spent = [
      purchase('p1', '2026-07-08T12:30:00'),
      purchase('p2', '2026-07-08T08:00:00'),
    ];
    const feed = buildFeed(entries, [], [], [], [], [], [], [], [], spent);
    expect(feed.map(idOf)).toEqual(['e1', 'p1', 'e2', 'p2']);
    expect(feed[1]).toEqual({ kind: 'spending', spending: spent[0] });
    // Only entries carry an index for keyboard selection.
    expect(feed.filter(i => i.kind === 'entry')).toHaveLength(2);
  });

  it("files a month's timelapse at its last day's close, under that day's map", () => {
    const month = {
      month: '2026-06',
      archivedAt: '2026-07-01T03:59:59',
      videoUrl: '/api/location/timelapses/2026-06.mp4?v=abc',
      posterUrl: '/api/location/timelapses/2026-06.jpg?v=abc',
    };
    const map = locationDay('2026-06-30', '2026-07-01T03:59:59');
    const feed = buildFeed(
      [entry('e1', '2026-07-01T09:00:00'), entry('e2', '2026-06-30T20:00:00')],
      [],
      [],
      [],
      [],
      [],
      [],
      [],
      [map],
      [],
      [month]
    );
    expect(feed.map(i => i.kind)).toEqual([
      'entry',
      'location',
      'timelapse',
      'entry',
    ]);
    expect(feed[2]).toEqual({ kind: 'timelapse', timelapse: month });
  });
});
