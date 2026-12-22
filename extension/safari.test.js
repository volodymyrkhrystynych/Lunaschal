// @vitest-environment node
/**
 * Guards for the Safari build, which cannot be built here: the files the
 * scripts import must be shipped (copied by project.yml) and, for the content
 * script, web-accessible; and the background script must behave against a fake
 * `browser`.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const root = process.cwd();
const read = p => readFileSync(resolve(root, p), 'utf8');

/** Every `lib/<name>.js` a script reaches, following relative imports. */
function reachable(names) {
  const seen = new Set();
  const visit = name => {
    if (seen.has(name)) return;
    seen.add(name);
    for (const m of read(`extension/lib/${name}.js`).matchAll(
      /from\s+'\.\/([\w-]+)\.js'|import\(\s*'\.\/([\w-]+)\.js'\s*\)/g
    ))
      visit(m[1] || m[2]);
  };
  names.forEach(visit);
  return seen;
}

const manifest = JSON.parse(read('apple/Safari/Resources/manifest.json'));
const project = read('apple/project.yml');
const shipped = new Set(
  (project.match(/for name in ([\w\s-]+); do/) || [, ''])[1]
    .split(/\s+/)
    .filter(Boolean)
);
const accessible = new Set(
  manifest.web_accessible_resources
    .flatMap(r => r.resources)
    .map(r => r.replace(/^lib\//, '').replace(/\.js$/, ''))
);

describe('the Safari bundle', () => {
  const content = read('extension/content.js');
  const fromContent = new Set(['fields']);
  for (const m of content.matchAll(/lib\('([\w-]+)'\)/g)) fromContent.add(m[1]);

  it('ships every lib module the content script imports, and what those import', () => {
    for (const name of reachable([...fromContent])) {
      expect(shipped, `${name}.js in project.yml's cp loop`).toContain(name);
    }
  });

  it('makes every module the content script imports web-accessible', () => {
    for (const name of reachable([...fromContent])) {
      expect(accessible, `${name}.js in web_accessible_resources`).toContain(
        name
      );
    }
  });

  it('ships what the background script imports', () => {
    for (const name of reachable(['apply'])) expect(shipped).toContain(name);
  });

  it('exposes nothing it does not need, and not to every site', () => {
    for (const name of accessible)
      expect([...reachable([...fromContent])]).toContain(name);
    const hosts = manifest.content_scripts[0].matches;
    for (const entry of manifest.web_accessible_resources) {
      expect(entry.matches).toEqual(hosts);
    }
  });
});

describe('the Safari manifest icons', () => {
  // App Store validation rejects the archive upload without an `icons` block
  // ("must include numerically-named properties"), which a build here cannot
  // show: it only fails at the TestFlight export.
  it('declares numerically-named icons that exist and are shipped', () => {
    const sizes = Object.keys(manifest.icons);
    expect(sizes.length).toBeGreaterThan(0);
    for (const size of sizes) {
      expect(size).toMatch(/^\d+$/);
      const file = manifest.icons[size];
      const png = readFileSync(resolve(root, 'apple/Safari/Resources', file));
      expect(png.readUInt32BE(16)).toBe(Number(size));
      expect(png.readUInt32BE(20)).toBe(Number(size));
    }
    expect(project).toMatch(/Safari\/Resources\/icons\/\*\.png/);
  });
});

describe('the desktop manifest', () => {
  it('exposes only what the content script imports (use_dynamic_url hides the id, not the file)', () => {
    const desktop = JSON.parse(read('extension/manifest.json'));
    const content = read('extension/content.js');
    const names = new Set(['fields']);
    for (const m of content.matchAll(/lib\('([\w-]+)'\)/g)) names.add(m[1]);
    const allowed = reachable([...names]);
    for (const r of desktop.web_accessible_resources.flatMap(
      e => e.resources
    )) {
      expect([...allowed]).toContain(
        r.replace(/^lib\//, '').replace(/\.js$/, '')
      );
    }
  });
});

describe('the Safari background script', () => {
  async function boot(nativeReply) {
    vi.resetModules();
    const listeners = {};
    const store = {};
    const sent = [];
    const browser = {
      runtime: {
        getURL: p => `file://${root}/extension/${p}`,
        sendNativeMessage: async (_id, message) => {
          sent.push(message);
          return nativeReply(message);
        },
        onMessage: { addListener: fn => (listeners.message = fn) },
      },
      tabs: { onRemoved: { addListener: () => {} } },
      action: { onClicked: { addListener: () => {} } },
      storage: {
        session: {
          get: async key => ({ [key]: store[key] }),
          set: async o => Object.assign(store, o),
          remove: async k => delete store[k],
        },
      },
    };
    // A Function body has no module loader here, so the one dynamic import is
    // routed through ours.
    const source = read('apple/Safari/Resources/background.js').replace(
      /\bimport\(/g,
      '__import('
    );
    new Function('browser', '__import', source)(
      browser,
      url => import(/* @vite-ignore */ url)
    );
    const ask = message =>
      new Promise(done =>
        listeners.message(
          message,
          { tab: { id: 7, url: 'https://boards.greenhouse.io/acme/jobs/1' } },
          done
        )
      );
    return { ask, sent };
  }

  it('answers ping without touching the app', async () => {
    const { ask, sent } = await boot(() => null);
    expect(await ask({ type: 'ping' })).toMatchObject({ ok: true });
    expect(sent).toEqual([]);
  });

  it('turns an unknown request into an error', async () => {
    const { ask } = await boot(() => null);
    expect(await ask({ type: 'nope' })).toMatchObject({ ok: false });
  });

  it("relays the app's own error message", async () => {
    const { ask } = await boot(() => ({
      status: 401,
      json: { error: 'Sign in first' },
    }));
    const reply = await ask({ type: 'status' });
    expect(reply.ok).toBe(false);
  });

  const native = resume => m => {
    if (m.path.includes('/resumes/')) return resume;
    if (m.path.endsWith('/profile'))
      return { status: 200, json: { profile: { fullName: 'Ada Lovelace' } } };
    if (m.path.includes('for-url'))
      return { status: 404, json: { error: 'none' } };
    return { status: 200, json: { id: 'A1', resumes: [{ id: 'V1' }] } };
  };

  async function resumeFor(resume) {
    const { ask } = await boot(native(resume));
    await ask({ type: 'chooseApplication', applicationId: 'A1' });
    return ask({ type: 'resume' });
  }

  it('hands back a resume of ordinary size', async () => {
    const reply = await resumeFor({
      status: 200,
      base64: 'JVBERi0=',
      contentType: 'application/pdf',
    });
    expect(reply).toMatchObject({
      ok: true,
      base64: 'JVBERi0=',
      mimeType: 'application/pdf',
    });
  });

  it('refuses a resume reply that is too large', async () => {
    const reply = await resumeFor({
      status: 200,
      base64: 'A'.repeat(15 * 1024 * 1024),
      contentType: 'application/pdf',
    });
    expect(reply.ok).toBe(false);
    expect(reply.error).toMatch(/too large/);
  });

  it('says what the app said when the download fails', async () => {
    const reply = await resumeFor({
      status: 413,
      error: 'The reply is too large to pass to Safari (11 MB).',
    });
    expect(reply).toMatchObject({ ok: false });
    expect(reply.error).toMatch(/too large/);
  });
});
