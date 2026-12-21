// @vitest-environment jsdom
/**
 * The content script against a real (jsdom) form: what a fill writes, what it
 * leaves alone, and what Undo takes back. It is a classic script that talks
 * only to `chrome`, so a fake `chrome` is all it needs.
 */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

let tell;
let replies;
let sent;

beforeEach(async () => {
  vi.resetModules();
  delete window.__lunaschalApply;
  replies = {
    status: () => ({ application: null }),
    recordAnswers: () => ({ written: 0 }),
    recordFillRun: () => ({}),
  };
  sent = [];
  globalThis.CSS ??= { escape: s => s };
  Element.prototype.getBoundingClientRect = () => ({
    top: 10,
    left: 10,
    right: 110,
    bottom: 30,
    width: 100,
    height: 20,
  });
  globalThis.chrome = {
    runtime: {
      getURL: path => `${process.cwd()}/extension/${path}`,
      sendMessage: async (message, done) => {
        sent.push(message);
        try {
          done({ ok: true, ...(await replies[message.type](message)) });
        } catch (error) {
          done({ ok: false, error: error.message });
        }
      },
      onMessage: {
        addListener: listener => {
          tell = type => listener({ type }, null, () => {});
        },
      },
    },
    storage: { local: { get: async () => ({}), set: async () => {} } },
  };
});

afterEach(() => {
  document.body.innerHTML = '';
  document.querySelectorAll('[id^="lunaschal"]').forEach(el => el.remove());
});

async function open(html) {
  document.body.innerHTML = html;
  await import('./content.js');
  await vi.waitFor(() =>
    expect(document.querySelector('#lunaschal-apply-bar')).toBeTruthy()
  );
}

const answering = table => message => ({
  answers: message.questions.map(q => ({
    label: q.label,
    answer: table[q.label] ?? '',
    source: table[q.label] ? 'profile' : 'unanswered',
  })),
});
const q = selector => document.querySelector(selector);
const recorded = () => sent.filter(m => m.type === 'recordAnswers');

it('leaves a field alone that was typed in while the answers were on their way', async () => {
  let arrive;
  replies.answerQuestions = async message => {
    await new Promise(resolve => (arrive = resolve));
    return answering({ Email: 'ada@example.com', City: 'Toronto' })(message);
  };
  await open(
    '<input aria-label="Email" id="e"><input aria-label="City" id="c">'
  );
  tell('fillVisible');
  await vi.waitFor(() => expect(arrive).toBeTruthy());
  q('#e').value = 'mine@example.com';
  arrive();
  await vi.waitFor(() => expect(q('#c').value).toBe('Toronto'));
  expect(q('#e').value).toBe('mine@example.com');
});

it('undoes a fill but keeps what was changed since', async () => {
  replies.answerQuestions = answering({
    Email: 'ada@example.com',
    City: 'Toronto',
    Phone: '+14165550100',
  });
  await open(`<input aria-label="Email" id="e"><input aria-label="City" id="c">
    <input aria-label="Phone" id="p">`);
  tell('fillVisible');
  await vi.waitFor(() => expect(recorded()).toHaveLength(1));
  q('#c').value = 'Montreal';
  q('#p').value = '+1 416 555 0100'; // the page's own formatting, not an edit
  tell('undo');
  expect([q('#e').value, q('#c').value, q('#p').value]).toEqual([
    '',
    'Montreal',
    '',
  ]);
  expect(recorded()[1].answers.map(a => [a.question, a.source])).toEqual([
    ['Phone', 'unanswered'],
    ['Email', 'unanswered'],
  ]);
});

it('picks only the option an answer names, and ticks only on a yes', async () => {
  replies.answerQuestions = answering({
    Gender: 'Male',
    Country: 'Niger',
    'I am authorized': 'Canadian citizen',
    Subscribe: 'Yes',
  });
  await open(`
    <fieldset><legend>Gender</legend>
      <label><input type="radio" name="g" value="1" id="f"> Female</label>
      <label><input type="radio" name="g" value="2" id="m"> Male</label></fieldset>
    <select aria-label="Country" id="c"><option value="">Select…</option>
      <option value="ng">Nigeria</option></select>
    <input type="checkbox" aria-label="I am authorized" id="a">
    <input type="checkbox" aria-label="Subscribe" id="s">`);
  tell('fillVisible');
  await vi.waitFor(() => expect(recorded()).toHaveLength(1));
  expect([q('#f').checked, q('#m').checked]).toEqual([false, true]);
  expect(q('#c').value).toBe('');
  expect([q('#a').checked, q('#s').checked]).toEqual([false, true]);
  // Neither was answered, so both are pointed out and neither is recorded.
  expect(q('#a').style.outline).not.toBe('');
  expect(recorded()[0].answers.map(a => a.question)).toEqual([
    'Gender',
    'Subscribe',
  ]);
});

it('asks which application the page is as soon as it opens', async () => {
  await open('<input aria-label="Email">');
  expect(sent[0].type).toBe('status');
});

it('gives the page no way into the panel or the bar', async () => {
  await open('<input aria-label="Email">');
  expect(q('#lunaschal-apply-bar').shadowRoot).toBeNull();
});
