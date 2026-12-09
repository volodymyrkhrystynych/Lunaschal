// The Surface wall page (backend/wall/static/index.html) is a standalone
// script, not a React view, so it is loaded whole into jsdom here with a
// stubbed /api/wall and checked for what each mode puts on the screen.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { JSDOM } from 'jsdom';
import { afterEach, describe, expect, it } from 'vitest';

const html = readFileSync(
  resolve(__dirname, '../../backend/wall/static/index.html'),
  'utf8'
);

const weather = {
  location: { latitude: 43.65, longitude: -79.38, source: 'home' },
  available: true,
  fetchedAt: 0,
  stale: false,
  now: {
    temperature: -2.4,
    feelsLike: -6,
    humidity: 82,
    humidityWord: 'high',
    code: 71,
    label: 'Light snow',
    isDay: true,
  },
  today: { high: 1, low: -5 },
  summary: 'Light snow until about 14:00',
  tomorrow: 'Tomorrow: dry, high 3°',
  hours: [{ ts: 1_800_000_000, temperature: -2, precip: 60, code: 71 }],
  days: [
    {
      day: '2026-12-08',
      code: 3,
      label: 'Overcast',
      high: 3,
      low: -4,
      precip: 10,
    },
  ],
};

const standard = {
  mode: 'standard',
  generatedAt: 0,
  displayCode: '481516',
  weather,
  trends: [
    { key: 'journal', label: 'Journal', unit: '', values: [1, 2, 3, null, 4] },
  ],
  briefing: 'Slept well.',
  events: {
    today: [{ title: 'Dentist', time: '10:00', endTime: null, allDay: false }],
    tomorrow: [],
  },
  todos: { items: ['Renew passport'], total: 1 },
  habits: [
    { name: 'Walk', streak: 3, doneToday: false, days: Array(14).fill(1) },
  ],
  status: { jobsQueued: 2, backupAgeDays: 0 },
};

const display = {
  mode: 'display',
  generatedAt: 0,
  displayCode: '481516',
  weather,
};

let dom: JSDOM | null = null;
afterEach(() => {
  dom?.window.close();
  dom = null;
});

async function load(payload: unknown | Error): Promise<Document> {
  dom = new JSDOM(html, {
    url: 'http://luna.local/wall?phase=day',
    runScripts: 'dangerously',
    pretendToBeVisual: true,
    beforeParse(window) {
      (window as unknown as { fetch: unknown }).fetch = async () => {
        if (payload instanceof Error) throw payload;
        return { ok: true, json: async () => payload };
      };
      (window as unknown as { Image: unknown }).Image = class {
        set src(_: string) {}
      };
    },
  });
  // Let the first poll resolve and render.
  for (let i = 0; i < 5; i++) await new Promise(r => setTimeout(r, 0));
  return dom.window.document;
}

describe('wall page', () => {
  it('draws the whole day in standard mode', async () => {
    const doc = await load(standard);
    expect(doc.body.classList.contains('display')).toBe(false);
    expect(doc.getElementById('todos')!.textContent).toContain(
      'Renew passport'
    );
    expect(doc.getElementById('events')!.textContent).toContain('Dentist');
    expect(doc.getElementById('trends')!.textContent).toContain('Journal');
    expect(doc.getElementById('temp')!.textContent).toBe('−2°');
    expect(doc.getElementById('say')!.textContent).toBe(
      'Light snow until about 14:00'
    );
    expect(doc.getElementById('code')!.textContent).toContain('481516');
  });

  it('is weather only in display mode, with the sign-in code kept', async () => {
    const doc = await load(display);
    expect(doc.body.classList.contains('display')).toBe(true);
    expect(doc.getElementById('todos')!.textContent).toBe('');
    expect(doc.getElementById('trends')!.textContent).toBe('');
    expect(doc.getElementById('days')!.hidden).toBe(false);
    expect(doc.getElementById('days')!.textContent).toContain('Overcast');
    expect(doc.getElementById('code')!.textContent).toContain('481516');
  });

  it('empties the private sections when switched to display mode', async () => {
    const doc = await load(standard);
    expect(doc.getElementById('todos')!.textContent).toContain(
      'Renew passport'
    );
    const win = dom!.window as unknown as { fetch: unknown };
    win.fetch = async () => ({ ok: true, json: async () => display });
    doc.dispatchEvent(
      new dom!.window.KeyboardEvent('keydown', { key: 'r', bubbles: true })
    );
    for (let i = 0; i < 5; i++) await new Promise(r => setTimeout(r, 0));
    expect(doc.body.classList.contains('display')).toBe(true);
    const html = doc.body.innerHTML;
    for (const text of ['Renew passport', 'Dentist', 'Journal', 'Walk']) {
      expect(html).not.toContain(text);
    }
  });

  it('shows nothing private before Luna has answered', async () => {
    const doc = await load(new Error('offline'));
    expect(doc.body.classList.contains('display')).toBe(true);
    expect(doc.getElementById('luna')!.textContent).toBe('Luna unreachable');
  });
});
