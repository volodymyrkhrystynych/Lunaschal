// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import {
  HISTORY_URL,
  DEEP_SCROLLS,
  SHALLOW_SCROLLS,
  createRunner,
  parseClock,
  resolveDay,
  scrapeHistory,
  toIngestItems,
} from './ytHistory.js';

// Thursday, 17 December 2026.
const NOW = new Date(2026, 11, 17, 15, 0);

describe('resolveDay', () => {
  it.each([
    ['Today', '2026-12-17'],
    ['Yesterday', '2026-12-16'],
    ['Tuesday', '2026-12-15'],
    ['Thursday', '2026-12-10'], // the same weekday is last week, never today
    ['Dec 5', '2026-12-05'],
    ['December 5', '2026-12-05'],
    ['Sat, Dec 5', '2026-12-05'],
    ['5 Dec', '2026-12-05'],
    ['Dec 5, 2025', '2025-12-05'],
    ['Dec 28', '2025-12-28'], // still ahead this year → last year's
  ])('%s → %s', (heading, day) => {
    expect(resolveDay(heading, NOW)).toBe(day);
  });

  it('names the same day for Today at 01:00 and at 05:00', () => {
    const early = new Date(2026, 11, 17, 1, 0);
    const late = new Date(2026, 11, 17, 5, 0);
    expect(resolveDay('Today', early)).toBe(resolveDay('Today', late));
    expect(resolveDay('Yesterday', early)).toBe('2026-12-16');
    expect(resolveDay('Yesterday', late)).toBe('2026-12-16');
  });

  it.each(['', null, 'Heute', 'Feb 30', 'Watched recently'])(
    'cannot read %j',
    heading => expect(resolveDay(heading, NOW)).toBeNull()
  );
});

describe('parseClock', () => {
  it('reads minutes and hours, and nothing else', () => {
    expect(parseClock('12:34')).toBe(754);
    expect(parseClock('1:02:03')).toBe(3723);
    expect(parseClock('0:19')).toBe(19);
    expect(parseClock('LIVE')).toBeNull();
    expect(parseClock('')).toBeNull();
  });
});

function renderer(
  id,
  title,
  { channel = 'Chan', clock = '10:00', progress } = {}
) {
  return `
    <ytd-video-renderer>
      <ytd-thumbnail>
        <a href="/watch?v=${id}&pp=abc"></a>
        <ytd-thumbnail-overlay-time-status-renderer><span id="text"> ${clock} </span></ytd-thumbnail-overlay-time-status-renderer>
        ${progress != null ? `<ytd-thumbnail-overlay-resume-playback-renderer><div id="progress" style="width: ${progress}%"></div></ytd-thumbnail-overlay-resume-playback-renderer>` : ''}
      </ytd-thumbnail>
      <a id="video-title" href="/watch?v=${id}&pp=abc" title="${title}">  ${title}  </a>
      <ytd-channel-name><a href="/@c">${channel}</a></ytd-channel-name>
    </ytd-video-renderer>`;
}

function page(sections) {
  document.body.innerHTML = sections
    .map(
      ([heading, ...videos]) => `
      <ytd-item-section-renderer>
        <div id="header"><div id="title">${heading}</div></div>
        ${videos.join('')}
      </ytd-item-section-renderer>`
    )
    .join('');
}

describe('scrapeHistory', () => {
  it('reads titles, channels, lengths, progress and section headings', async () => {
    page([
      [
        'Today',
        renderer('aircAruvnKk', 'Neural nets', {
          clock: '18:40',
          progress: 40.4,
        }),
      ],
      ['Yesterday', renderer('dQw4w9WgXcQ', 'Music', { channel: 'Rick' })],
    ]);
    const { items, signedOut } = await scrapeHistory({ maxScrolls: 0 });
    expect(signedOut).toBe(false);
    expect(items).toEqual([
      {
        videoId: 'aircAruvnKk',
        title: 'Neural nets',
        channel: 'Chan',
        clock: '18:40',
        progress: 40,
        heading: 'Today',
      },
      {
        videoId: 'dQw4w9WgXcQ',
        title: 'Music',
        channel: 'Rick',
        clock: '10:00',
        progress: null,
        heading: 'Yesterday',
      },
    ]);
  });

  it('drops Shorts, lists the same video once per section, and counts it again on another day', async () => {
    page([
      ['Today', renderer('aircAruvnKk', 'A'), renderer('aircAruvnKk', 'A')],
      ['Yesterday', renderer('aircAruvnKk', 'A')],
    ]);
    document.body.insertAdjacentHTML(
      'beforeend',
      '<ytd-item-section-renderer><div id="header"><div id="title">Today</div></div>' +
        '<ytd-video-renderer><a id="video-title" href="/shorts/abcdefghijk" title="short"></a></ytd-video-renderer></ytd-item-section-renderer>'
    );
    const { items } = await scrapeHistory({ maxScrolls: 0 });
    expect(items.map(i => [i.heading, i.videoId])).toEqual([
      ['Today', 'aircAruvnKk'],
      ['Yesterday', 'aircAruvnKk'],
    ]);
  });

  it('scrolls until the page stops growing, then back to the top', async () => {
    page([['Today', renderer('aircAruvnKk', 'A')]]);
    window.scrollTo = vi.fn();
    await scrapeHistory({ maxScrolls: 5, settleMs: 0 });
    // First scroll sees the count change from -1; the second sees it unchanged.
    expect(window.scrollTo).toHaveBeenCalledTimes(3);
    expect(window.scrollTo).toHaveBeenLastCalledWith(0, 0);
  });
});

describe('toIngestItems', () => {
  it('turns headings into days and clocks into seconds', () => {
    expect(
      toIngestItems(
        [
          {
            videoId: 'aircAruvnKk',
            title: 'T',
            channel: '',
            clock: '1:00',
            progress: null,
            heading: 'Yesterday',
          },
        ],
        NOW
      )
    ).toEqual([
      {
        videoId: 'aircAruvnKk',
        title: 'T',
        channel: undefined,
        durationSeconds: 60,
        progress: undefined,
        day: '2026-12-16',
      },
    ]);
  });
});

describe('toIngestItems headings', () => {
  const base = {
    videoId: 'aircAruvnKk',
    title: 'T',
    clock: '',
    progress: null,
  };
  it('leaves out an item under a heading it cannot read, keeps a headless one', () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const out = toIngestItems(
      [
        { ...base, heading: 'Heute' },
        { ...base, videoId: 'dQw4w9WgXcQ', heading: '' },
      ],
      NOW
    );
    expect(out.map(i => i.videoId)).toEqual(['dQw4w9WgXcQ']);
    expect(out[0].day).toBeUndefined();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

describe('createRunner', () => {
  function harness({ total = 0, result, existing = null } = {}) {
    const listeners = new Set();
    const tabs = {
      onUpdated: {
        addListener: f => listeners.add(f),
        removeListener: f => listeners.delete(f),
      },
      get: vi.fn(async id => {
        if (!existing) throw new Error('No tab');
        return { id, url: existing, status: 'complete' };
      }),
      create: vi.fn(async () => ({ id: 7, status: 'complete' })),
      update: vi.fn(async id => {
        queueMicrotask(() =>
          listeners.forEach(f => f(id, { status: 'complete' }))
        );
      }),
      reload: vi.fn(async id => {
        queueMicrotask(() =>
          listeners.forEach(f => f(id, { status: 'complete' }))
        );
      }),
    };
    const scripting = { executeScript: vi.fn(async () => [{ result }]) };
    const send = vi.fn(async type =>
      type === 'ytHistoryStatus' ? { total } : { added: 2, seen: 1 }
    );
    const state = { tabId: existing ? 7 : null };
    return {
      tabs,
      scripting,
      send,
      state,
      runner: createRunner({ send, tabs, scripting, state, now: () => NOW }),
    };
  }
  const found = {
    items: [
      {
        videoId: 'aircAruvnKk',
        title: 'T',
        channel: '',
        clock: '',
        progress: null,
        heading: 'Today',
      },
    ],
  };

  it('opens a pinned background history tab the first time, scrolling deep', async () => {
    const h = harness({ total: 0, result: found });
    const out = await h.runner.tick();
    expect(h.tabs.create).toHaveBeenCalledWith({
      url: HISTORY_URL,
      active: false,
      pinned: true,
    });
    expect(h.scripting.executeScript.mock.calls[0][0].args[0].maxScrolls).toBe(
      DEEP_SCROLLS
    );
    expect(out).toEqual({ added: 2, seen: 1, read: 1 });
    expect(h.state.tabId).toBe(7);
  });

  it('reloads the tab it already has, and only skims once there is history', async () => {
    const h = harness({
      total: 50,
      result: found,
      existing: `${HISTORY_URL}?x=1`,
    });
    await h.runner.tick();
    expect(h.tabs.create).not.toHaveBeenCalled();
    expect(h.tabs.reload).toHaveBeenCalledWith(7);
    expect(h.scripting.executeScript.mock.calls[0][0].args[0].maxScrolls).toBe(
      SHALLOW_SCROLLS
    );
  });

  it('takes a tab the user navigated away back to the history page', async () => {
    const h = harness({
      total: 50,
      result: found,
      existing: 'https://www.youtube.com/watch?v=x',
    });
    await h.runner.tick();
    expect(h.tabs.update).toHaveBeenCalledWith(7, { url: HISTORY_URL });
    expect(h.tabs.create).not.toHaveBeenCalled();
  });

  it('does not miss a tab that finished loading before the listener could hear it', async () => {
    const h = harness({ total: 0, result: found });
    h.tabs.create.mockResolvedValue({ id: 7, status: 'loading' });
    h.tabs.get.mockResolvedValue({
      id: 7,
      status: 'complete',
      url: HISTORY_URL,
    });
    await expect(h.runner.tick()).resolves.toMatchObject({ read: 1 });
  });

  it('reads further back on request', async () => {
    const h = harness({ total: 50, result: found, existing: HISTORY_URL });
    await h.runner.tick({ deep: true });
    expect(h.scripting.executeScript.mock.calls[0][0].args[0].maxScrolls).toBe(
      DEEP_SCROLLS
    );
  });

  it('says so when the browser is signed out, and posts nothing', async () => {
    const h = harness({ result: { items: [], signedOut: true } });
    await expect(h.runner.tick()).rejects.toThrow(/Sign in to YouTube/);
    expect(h.send).not.toHaveBeenCalledWith(
      'ytHistoryIngest',
      expect.anything()
    );
  });

  it('says so when the page has no videos', async () => {
    const h = harness({ result: { items: [], signedOut: false } });
    await expect(h.runner.tick()).rejects.toThrow(/No videos found/);
  });
});
