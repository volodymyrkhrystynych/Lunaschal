/**
 * The part that touches the page: read the form, fill it, attach the resume.
 *
 * Injected on demand by the service worker, as a classic script, so it holds
 * no imports at the top level — `lib/fields.js` arrives through a dynamic
 * import of an extension URL (which is why it is in web_accessible_resources).
 *
 * It never calls the backend. Everything goes through the service worker; see
 * the CORS note in background.js.
 */
(() => {
  // Re-injection is normal — every context-menu click calls executeScript when
  // the ping fails, and a race can let two through.
  if (window.__lunaschalApply) return;
  window.__lunaschalApply = true;

  let fieldsModule = null;
  async function fields() {
    if (!fieldsModule) {
      fieldsModule = await import(chrome.runtime.getURL('lib/fields.js'));
    }
    return fieldsModule;
  }

  const modules = {};
  async function lib(name) {
    if (!modules[name]) {
      modules[name] = await import(chrome.runtime.getURL(`lib/${name}.js`));
    }
    return modules[name];
  }

  function send(type, payload = {}) {
    return new Promise((resolve, reject) => {
      chrome.runtime.sendMessage({ type, ...payload }, response => {
        if (chrome.runtime.lastError) {
          reject(new Error(chrome.runtime.lastError.message));
        } else if (!response?.ok) {
          reject(new Error(response?.error || 'Lunaschal failed.'));
        } else {
          resolve(response);
        }
      });
    });
  }

  // ------------------------------------------------------------------------
  // Writing into a field
  // ------------------------------------------------------------------------

  /**
   * Set a control's value so that React notices.
   *
   * React tracks the last value it wrote on the DOM node and ignores an
   * `input` event whose value matches, so a plain `el.value = x` updates the
   * pixels and leaves the component state stale — the form then submits empty.
   * Going through the prototype's native setter is what defeats the tracker.
   * Nearly every modern ATS is React, so this is the normal path, not a
   * workaround for one site. Do not "simplify" it back to `el.value =`.
   */
  function setNativeValue(el, value) {
    const prototype =
      {
        textarea: HTMLTextAreaElement,
        select: HTMLSelectElement,
      }[el.tagName.toLowerCase()] || HTMLInputElement;

    const setter = Object.getOwnPropertyDescriptor(
      prototype.prototype,
      'value'
    )?.set;
    if (setter) setter.call(el, value);
    else el.value = value;

    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function setChecked(el, checked) {
    const setter = Object.getOwnPropertyDescriptor(
      HTMLInputElement.prototype,
      'checked'
    )?.set;
    if (setter) setter.call(el, checked);
    else el.checked = checked;
    el.dispatchEvent(new Event('click', { bubbles: true }));
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  }

  /** Put `answer` in the field. False when the field cannot hold it as given. */
  function fillOne(field, answer) {
    if (!answer) return false;
    const el = field.element;
    const type = (el.getAttribute('type') || '').toLowerCase();
    const { matchOption, radioGroup, radioOption } = fieldsModule;

    if (el.tagName.toLowerCase() === 'select') {
      const options = Array.from(el.options || []);
      let at = matchOption(
        options.map(o => o.textContent || o.value),
        answer
      );
      if (at < 0)
        at = matchOption(
          options.map(o => o.value),
          answer
        );
      if (at < 0) return false;
      setNativeValue(el, options[at].value);
      return true;
    }

    if (type === 'checkbox') {
      const said = /^\s*(yes|true|no|false)\s*$/i.exec(answer)?.[1];
      // Only a plain yes or no is about the box. "Canadian citizen" is not,
      // and leaving it unticked would count as having answered no.
      if (!said) return false;
      setChecked(el, /^(yes|true)$/i.test(said));
      return true;
    }

    if (type === 'radio') {
      const group = radioGroup(el);
      let at = matchOption(group.map(radioOption), answer);
      if (at < 0)
        at = matchOption(
          group.map(r => r.value),
          answer
        );
      if (at < 0) return false;
      setChecked(group[at], true);
      return true;
    }

    setNativeValue(el, answer);
    return true;
  }

  /**
   * Carry out a plan, one undo step and one record per field that took it.
   *
   * Answers take seconds to come back and the form is live all that time, so
   * each field is looked at again right before it is written: one the person
   * has typed in since, or the page has thrown away, is left alone. `missed`
   * is the indexes of fields that could not hold their answer.
   */
  function applyPlan(batch, plan) {
    const undo = [];
    const filled = [];
    const missed = [];
    for (const step of plan) {
      const field = batch[step.index];
      if (!field.element.isConnected || fieldsModule.hasValue(field.element))
        continue;
      const saved = fillWithUndo(field, step.answer, step.source);
      if (!saved) {
        missed.push(step.index);
        continue;
      }
      undo.push(saved);
      filled.push({
        label: field.label,
        answer: step.answer,
        source: step.source,
      });
    }
    return { undo, filled, missed };
  }

  /** Fill one field; returns what Undo needs, or null if it did not take. */
  function fillWithUndo(field, answer, source) {
    const before = snapshot(field.element);
    const prior = filledBy.get(field.element);
    if (!fillOne(field, answer)) return null;
    noteFilled(field, source);
    return { ...before, prior, after: currentValue(field) };
  }

  // ------------------------------------------------------------------------
  // Attaching the resume
  // ------------------------------------------------------------------------

  /**
   * Put a File into a file input.
   *
   * `input.files` is only assignable from a `FileList`, and `DataTransfer` is
   * the one way to build one. Unlike text fields, React reads file inputs
   * straight off the DOM, so a plain `change` event is enough here.
   */
  function attachFile(input, { name, base64, mimeType }) {
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);

    const transfer = new DataTransfer();
    transfer.items.add(new File([bytes], name, { type: mimeType }));
    input.files = transfer.files;
    input.dispatchEvent(new Event('input', { bubbles: true }));
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  // ------------------------------------------------------------------------
  // The overlay
  // ------------------------------------------------------------------------
  //
  // In a shadow root so the page's CSS cannot restyle it into invisibility,
  // which on a heavily-styled careers page is otherwise a matter of time. A
  // closed one, and its buttons ignore clicks the page makes up: otherwise the
  // page could read the candidate's answers off it, or press Fill itself.

  let host = null;
  let shadow = null;

  function panel() {
    if (shadow) return shadow;
    host = document.createElement('div');
    host.id = 'lunaschal-apply-root';
    shadow = host.attachShadow({ mode: 'closed' });
    shadow.innerHTML = `
      <style>
        .panel {
          position: fixed; right: 16px; bottom: 76px; width: min(340px, calc(100vw - 32px));
          box-sizing: border-box;
          max-height: 60vh; overflow-y: auto; z-index: 2147483647;
          font: 13px/1.45 system-ui, sans-serif; color: #f4f4f5;
          background: #18181b; border: 1px solid #3f3f46; border-radius: 10px;
          box-shadow: 0 10px 30px rgba(0,0,0,.45); padding: 12px;
        }
        .row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
        .title { font-weight: 600; flex: 1; }
        .close { cursor: pointer; border: 0; background: none; color: #a1a1aa;
                 font-size: 16px; line-height: 1; }
        .item { border-top: 1px solid #27272a; padding: 8px 0; }
        .q { color: #a1a1aa; font-size: 12px; }
        .a { white-space: pre-wrap; }
        .badge { font-size: 10px; text-transform: uppercase; letter-spacing: .04em;
                 padding: 1px 5px; border-radius: 4px; border: 1px solid #3f3f46;
                 color: #a1a1aa; margin-left: 6px; }
        .badge.profile, .badge.bank { color: #4ade80; border-color: #14532d; }
        .badge.unanswered { color: #fbbf24; border-color: #78350f; }
        .error { color: #fca5a5; }
        .actions { display: flex; gap: 6px; margin-top: 10px; }
        .actions.list { flex-direction: column; }
        button.act { flex: 1; cursor: pointer; padding: 6px 8px; border-radius: 6px;
                     border: 1px solid #3f3f46; background: #27272a; color: #f4f4f5; }
        button.act:hover { background: #3f3f46; }
      </style>
      <div class="panel"><div class="row"><span class="title">Lunaschal</span>
      <button class="close" title="Close">×</button></div>
      <div class="body"></div><div class="actions"></div></div>
    `;
    shadow.querySelector('.close').addEventListener('click', () => {
      host.remove();
      host = null;
      shadow = null;
    });
    document.documentElement.appendChild(host);
    return shadow;
  }

  function render({
    title,
    items = [],
    error = '',
    actions = [],
    list = false,
  }) {
    const root = panel();
    placePanel();
    root.querySelector('.title').textContent = title || 'Lunaschal';

    const body = root.querySelector('.body');
    body.textContent = '';
    if (error) {
      const div = document.createElement('div');
      div.className = 'error';
      div.textContent = error;
      body.appendChild(div);
    }
    for (const item of items) {
      const wrap = document.createElement('div');
      wrap.className = 'item';
      const q = document.createElement('div');
      q.className = 'q';
      q.textContent = item.label;
      const badge = document.createElement('span');
      badge.className = `badge ${item.source}`;
      badge.textContent = item.source;
      q.appendChild(badge);
      const a = document.createElement('div');
      a.className = 'a';
      a.textContent = item.answer || '—';
      wrap.append(q, a);
      body.appendChild(wrap);
    }

    const bar = root.querySelector('.actions');
    bar.textContent = '';
    bar.classList.toggle('list', list);
    for (const action of actions) {
      const button = document.createElement('button');
      button.className = 'act';
      button.textContent = action.label;
      button.addEventListener('click', event => {
        if (event.isTrusted) action.onClick();
      });
      bar.appendChild(button);
    }
  }

  // ------------------------------------------------------------------------
  // Actions
  // ------------------------------------------------------------------------

  const pageUrl = () => location.href;

  async function recordFilled(filled) {
    if (!filled.length) return;
    await send('recordAnswers', {
      answers: filled.map(f => ({
        question: f.label,
        answer: f.answer,
        source: f.source,
        pageUrl: pageUrl(),
      })),
    });
  }

  /**
   * Answers for a batch of fields, one per field and in order. Only the empty
   * ones are asked about: a fill never overwrites a field that holds
   * something, so drafting an answer for one would spend a model call (on
   * the lane someone is waiting on) only to throw it away.
   */
  async function answersFor(batch) {
    const asked = batch.filter(f => !f.filled);
    const response = asked.length
      ? await send('answerQuestions', {
          questions: asked.map(f => ({
            label: f.label,
            type: f.type,
            options: f.options,
            autocomplete: f.autocomplete,
          })),
        })
      : { answers: [] };
    const got = response.answers || [];
    let next = 0;
    return batch.map(f =>
      f.filled ? { label: f.label, answer: '', source: 'kept' } : got[next++]
    );
  }

  async function fillForm() {
    render({ title: 'Reading the form…' });
    const { collectFields } = await fields();
    const found = collectFields(document);
    if (!found.length) {
      render({
        title: 'Lunaschal',
        error: 'No fillable questions found on this page.',
      });
      return;
    }
    // Before the answers are asked for: what is typed while they are on
    // their way is the candidate's own.
    noteSeen(found);

    render({
      title: `Answering ${found.length} question${found.length === 1 ? '' : 's'}…`,
    });
    // `answers.py` caps one batch at MAX_QUESTIONS (40) and returns a *short
    // list* rather than erroring, so a long Workday form would quietly leave
    // its tail empty. Chunking keeps the "one model call per batch" win — a
    // 100-field form costs three calls, not a hundred.
    const CHUNK = 40;
    const answers = [];
    try {
      for (let start = 0; start < found.length; start += CHUNK) {
        const batch = found.slice(start, start + CHUNK);
        answers.push(...(await answersFor(batch)));
        if (found.length > CHUNK) {
          render({ title: `Answering… ${answers.length} of ${found.length}` });
        }
      }
    } catch (error) {
      render({ title: 'Lunaschal', error: error.message });
      return;
    }

    // A field that already holds something is left alone — typed by the
    // candidate, or filled by the ATS from the resume. See lib/fill.js.
    const { planFill, sourceToRecord } = await lib('fill');
    const first = applyPlan(found, planFill(found, answers).plan);
    const filled = first.filled;
    const batchUndo = first.undo;

    // Some ATSes reveal follow-up questions only after a select, checkbox, or
    // radio answer fires its change handlers. Re-scan a bounded number of
    // times, answering only controls that were not present in an earlier
    // round. Boundedness prevents a page that constantly remounts controls
    // from turning one click into an infinite fill loop.
    const seenElements = new Set(found.map(field => field.element));
    for (let round = 0; round < 3; round += 1) {
      await new Promise(resolve => setTimeout(resolve, 150));
      const revealed = collectFields(document).filter(
        field => !seenElements.has(field.element)
      );
      if (!revealed.length) break;
      revealed.forEach(field => seenElements.add(field.element));
      noteSeen(revealed);

      for (let start = 0; start < revealed.length; start += CHUNK) {
        const batch = revealed.slice(start, start + CHUNK);
        let nextAnswers;
        try {
          nextAnswers = await answersFor(batch);
        } catch (error) {
          render({ title: 'Lunaschal', error: error.message });
          return;
        }
        const more = applyPlan(batch, planFill(batch, nextAnswers).plan);
        batchUndo.push(...more.undo);
        filled.push(...more.filled);
        found.push(...batch);
        answers.push(...nextAnswers);
      }
    }

    render({
      title: `Filled ${filled.length} of ${found.length}`,
      items: answers.map((a, i) => ({
        label: found[i]?.label ?? a.label,
        answer: a.answer,
        source: a.source,
      })),
      actions: [
        {
          label: 'Save answers to Lunaschal',
          onClick: async () => {
            try {
              const answersToSave = answers
                .map((a, i) => {
                  // Read the DOM back rather than trusting what was sent: the
                  // person may have corrected a field after it was filled.
                  const current = currentValue(found[i]);
                  const source = sourceToRecord(
                    filledBy.get(found[i]?.element),
                    current,
                    firstSeen.get(found[i]?.element)
                  );
                  if (!source) return null;
                  return {
                    question: found[i]?.label ?? a.label,
                    answer: current ?? a.answer,
                    source,
                    pageUrl: pageUrl(),
                  };
                })
                .filter(Boolean);
              const { written } = await send('recordAnswers', {
                answers: answersToSave,
              });
              render({ title: `Saved ${written} answers` });
            } catch (error) {
              render({ title: 'Lunaschal', error: error.message });
            }
          },
        },
        { label: 'Attach resume', onClick: attachResume },
      ],
    });

    // Record immediately as well as on the button: intercepting a submit is
    // unreliable on SPA forms, many of which never fire one.
    if (batchUndo.length) undoStack.push(batchUndo);
    showBar();
    recordFilled(filled).catch(() => {});
    send('recordFillRun', {
      pageTitle: document.title,
      fields: found.map((field, index) => ({
        label: field.label,
        answer: currentValue(field) ?? answers[index]?.answer ?? '',
        source: answers[index]?.source ?? 'unanswered',
      })),
    }).catch(() => {});
  }

  function currentValue(field) {
    if (!field?.element) return null;
    const el = field.element;
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'checkbox') return el.checked ? 'Yes' : 'No';
    if (type === 'radio') {
      const chosen = fieldsModule.radioGroup(el).find(r => r.checked);
      return chosen ? fieldsModule.radioOption(chosen) : null;
    }
    if (el.tagName.toLowerCase() === 'select') {
      // The option's text, which is what an answer names; its value is
      // often a code ("ON") or an id, and comparing against that would make
      // every untouched fill look like a hand edit.
      // A select back on its placeholder ("Select…", an empty value) is
      // unanswered, by the same rule as lib/fields.js's hasValue.
      const option = el.options?.[el.selectedIndex];
      if (!option || !option.value) return '';
      if (/^\s*(select|choose|please|--|—)/i.test(option.textContent || ''))
        return '';
      return option.text.trim();
    }
    return el.value ?? null;
  }

  // Who filled each field, read back right after it went in, and what each
  // held when a fill first saw it. Saving the form's answers uses both to
  // record only the candidate's own words as theirs (lib/fill.js).
  const filledBy = new WeakMap();
  const firstSeen = new WeakMap();
  function noteFilled(field, source) {
    filledBy.set(field.element, {
      label: field.label,
      answer: currentValue(field) ?? '',
      source,
    });
  }
  function noteSeen(fields) {
    for (const f of fields) {
      if (!firstSeen.has(f.element))
        firstSeen.set(f.element, currentValue(f) ?? '');
    }
  }

  let lastEditable = null;
  document.addEventListener(
    'contextmenu',
    event => {
      const target = event.target;
      if (target?.matches?.('input, textarea, select, [contenteditable]')) {
        lastEditable = target;
      }
    },
    true
  );

  async function answerFocused() {
    const el =
      lastEditable && document.contains(lastEditable)
        ? lastEditable
        : document.activeElement;
    if (!el || !el.matches?.('input, textarea, select')) {
      render({
        title: 'Lunaschal',
        error: 'Right-click inside a form field first.',
      });
      return;
    }

    const { deriveLabel, classify, optionsFor } = await fields();
    const label = deriveLabel(el);
    if (!label) {
      render({
        title: 'Lunaschal',
        error: 'That field has no readable label.',
      });
      return;
    }

    render({ title: `Answering “${label}”…` });
    try {
      const { answers } = await send('answerQuestions', {
        questions: [{ label, type: classify(el), options: optionsFor(el) }],
      });
      const answer = answers[0];
      if (!answer || answer.source === 'unanswered') {
        render({
          title: 'Lunaschal',
          error: 'No answer could be produced for that.',
        });
        return;
      }
      if (!fillWithUndo({ element: el, label }, answer.answer, answer.source)) {
        render({
          title: 'This field could not take the answer',
          items: [{ label, answer: answer.answer, source: answer.source }],
        });
        return;
      }
      render({
        title: 'Filled',
        items: [{ label, answer: answer.answer, source: answer.source }],
      });
      recordFilled([
        { label, answer: answer.answer, source: answer.source },
      ]).catch(() => {});
    } catch (error) {
      render({ title: 'Lunaschal', error: error.message });
    }
  }

  async function attachResume() {
    render({ title: 'Fetching your resume…' });
    try {
      const { findResumeInputs } = await fields();
      const inputs = findResumeInputs(document);
      if (!inputs.length) {
        render({
          title: 'Lunaschal',
          error: 'No file upload found on this page.',
        });
        return;
      }
      const file = await send('resume', { ext: 'pdf' });
      attachFile(inputs[0], file);
      render({ title: `Attached ${file.name}` });
    } catch (error) {
      render({ title: 'Lunaschal', error: error.message });
    }
  }

  /** Insert dictated text at the caret of the last field the user touched. */
  function insertDictation(text) {
    const el =
      lastEditable && document.contains(lastEditable) ? lastEditable : null;
    if (!el) return false;
    const existing = el.value ?? '';
    setNativeValue(el, existing ? `${existing} ${text}` : text);
    return true;
  }

  // ------------------------------------------------------------------------
  // The floating bar
  // ------------------------------------------------------------------------
  //
  // Four buttons over the form, draggable out of the way of whatever they
  // cover, remembered per site, and kept above the iPhone keyboard. Its own
  // shadow root for the panel's reason.

  // Last field the person was in — what "Draft this field" and dictation mean.
  document.addEventListener(
    'focusin',
    event => {
      if (
        event.target?.matches?.('input, textarea, select, [contenteditable]')
      ) {
        lastEditable = event.target;
      }
    },
    true
  );

  /** What a field held before a fill, so Undo can put it back. */
  function snapshot(el) {
    const type = (el.getAttribute('type') || '').toLowerCase();
    if (type === 'checkbox') return { el, checked: el.checked };
    if (type === 'radio') {
      const group = fieldsModule.radioGroup(el);
      return { el, radio: group, chosen: group.find(r => r.checked) || null };
    }
    return { el, value: el.value };
  }

  function restore(saved) {
    if ('checked' in saved) setChecked(saved.el, saved.checked);
    else if (saved.radio) {
      saved.radio.forEach(r => {
        if (r.checked && r !== saved.chosen) setChecked(r, false);
      });
      if (saved.chosen) setChecked(saved.chosen, true);
    } else setNativeValue(saved.el, saved.value);
  }

  // One entry per fill, newest last: Undo takes back a whole fill at once.
  const undoStack = [];

  // Fields a fill could not answer, outlined until the person types in them.
  const NEEDS_YOU = '2px solid #f59e0b';
  function markNeedsYou(el) {
    el.style.outline = NEEDS_YOU;
    el.addEventListener('input', () => (el.style.outline = ''), { once: true });
  }

  let bar = null;

  // A form embedded in the company's own page runs in a frame as tall as the
  // form, which never scrolls: "fixed" there can be far off the screen, and
  // every field counts as visible. Only an IntersectionObserver can see past
  // the frame's edge, and it says where the screen is in the frame's terms.
  const embedded = window.top !== window;
  let frameView = null;

  function measureFrame() {
    return new Promise(resolve => {
      const observer = new IntersectionObserver(entries => {
        observer.disconnect();
        const r = entries[entries.length - 1].intersectionRect;
        if (r.width && r.height)
          frameView = {
            width: r.width,
            height: r.height,
            left: r.left,
            top: r.top,
          };
        resolve();
      });
      observer.observe(document.documentElement);
    });
  }

  async function visibleArea() {
    if (embedded) await measureFrame();
    return visual();
  }

  function visual() {
    if (frameView) return frameView;
    const vv = window.visualViewport;
    return vv
      ? {
          width: vv.width,
          height: vv.height,
          left: vv.offsetLeft,
          top: vv.offsetTop,
        }
      : { width: innerWidth, height: innerHeight, left: 0, top: 0 };
  }

  /** Keep the panel beside the bar, on whichever side of it has the room. */
  function placePanel() {
    if (!shadow || !bar) return;
    const view = visual();
    const at = bar.el.getBoundingClientRect();
    const above = at.top - view.top;
    const below = view.top + view.height - at.bottom;
    const el = shadow.querySelector('.panel');
    el.style.bottom = 'auto';
    el.style.top = `${above > below ? at.top - 8 : at.bottom + 8}px`;
    el.style.transform = above > below ? 'translateY(-100%)' : 'none';
    el.style.maxHeight = `${Math.max(80, Math.min(view.height * 0.6, Math.max(above, below) - 20))}px`;
  }

  /**
   * Run `check` every `ms` while something is still changing, and stop after
   * `maxIdle` quiet ticks in a row (never while the tab is hidden). A page
   * that has settled costs nothing; any sign of life — a tap, a key, a
   * return to the tab, the address changing — starts it again. `check`
   * returns true when it saw a change.
   */
  function pollWhileActive(check, ms, maxIdle, { watchDom = false } = {}) {
    let timer = null;
    let idle = 0;
    async function tick() {
      timer = null;
      if (document.hidden) return;
      let changed = false;
      try {
        changed = await check();
      } catch {
        changed = false;
      }
      idle = changed ? 0 : idle + 1;
      if (idle < maxIdle) timer = setTimeout(tick, ms);
    }
    function wake() {
      idle = 0;
      if (!timer && !document.hidden) timer = setTimeout(tick, ms);
    }
    for (const type of [
      'pointerdown',
      'touchstart',
      'keydown',
      'focus',
      'visibilitychange',
      'popstate',
      'hashchange',
      'resize',
      'scroll',
      'wheel',
    ]) {
      addEventListener(type, wake, { passive: true, capture: true });
    }
    // A SPA changes the address with pushState, which a content script (an
    // isolated world) cannot hook and which fires no event of its own. The
    // Navigation API reports it where it exists; elsewhere a debounced
    // observer on the document wakes us, since a route change redraws the page.
    try {
      if (typeof navigation !== 'undefined' && navigation.addEventListener) {
        navigation.addEventListener('navigate', wake);
      }
    } catch {
      /* not available */
    }
    if (watchDom && typeof MutationObserver !== 'undefined') {
      let pending = null;
      const observe = () => {
        if (!document.body) return false;
        new MutationObserver(() => {
          if (pending) return;
          pending = setTimeout(() => {
            pending = null;
            wake();
          }, 500);
        }).observe(document.body, { childList: true, subtree: true });
        return true;
      };
      if (!observe())
        addEventListener('DOMContentLoaded', observe, { once: true });
    }
    wake();
    return wake;
  }

  /**
   * Follow the outer page's scrolling, which the frame gets no event for. It
   * stops once the frame has held still for a few seconds, and starts again
   * on the next touch or when the frame comes back into view.
   */
  function followFrame() {
    if (!embedded) return;
    pollWhileActive(
      async () => {
        const was = JSON.stringify(frameView);
        await measureFrame();
        if (JSON.stringify(frameView) === was) return false;
        placeBar();
        return true;
      },
      400,
      8
    );
  }

  async function placeBar() {
    if (!bar) return;
    const { fromStored, storageKey } = await lib('overlay');
    const view = visual();
    const size = { width: bar.el.offsetWidth, height: bar.el.offsetHeight };
    let stored = null;
    try {
      stored = (await chrome.storage.local.get(storageKey(location.hostname)))[
        storageKey(location.hostname)
      ];
    } catch {
      stored = null;
    }
    const at = fromStored(stored, size, view);
    bar.el.style.left = `${at.x + view.left}px`;
    bar.el.style.top = `${at.y + view.top}px`;
    placePanel();
  }

  async function showBar() {
    if (bar) {
      bar.el.querySelector('.undo').hidden = undoStack.length === 0;
      return;
    }
    const host = document.createElement('div');
    host.id = 'lunaschal-apply-bar';
    const root = host.attachShadow({ mode: 'closed' });
    root.innerHTML = `
      <style>
        .bar {
          position: fixed; z-index: 2147483647; display: flex; gap: 4px;
          align-items: center; padding: 4px; border-radius: 12px;
          background: #18181b; border: 1px solid #3f3f46;
          box-shadow: 0 8px 24px rgba(0,0,0,.4); touch-action: none;
          font: 13px/1 system-ui, sans-serif; color: #f4f4f5;
          -webkit-user-select: none; user-select: none;
          flex-wrap: wrap; max-width: min(460px, calc(100vw - 24px));
          box-sizing: border-box;
        }
        .app { flex: 1 1 100%; text-align: left; overflow: hidden;
               text-overflow: ellipsis; white-space: nowrap; color: #a1a1aa; }
        .app.none { color: #fbbf24; }
        .grip { padding: 8px 4px; color: #71717a; cursor: grab; }
        button {
          font: inherit; color: inherit; background: #27272a; cursor: pointer;
          border: 1px solid #3f3f46; border-radius: 8px; padding: 8px 10px;
          min-height: 36px; touch-action: manipulation;
        }
        button:active { background: #3f3f46; }
        button[hidden] { display: none; }
        .bar.collapsed button:not(.toggle) { display: none; }
      </style>
      <div class="bar" role="toolbar" aria-label="Lunaschal">
        <button class="app none" title="The application this form is for. Tap to change it.">Choose application…</button>
        <span class="grip" aria-hidden="true">⋮⋮</span>
        <button class="fill" title="Fill the empty fields on screen from your profile and saved answers">Fill visible</button>
        <button class="draft" title="Write an answer for the field you were last in">Draft field</button>
        <button class="next" title="Go to the next empty field">Next empty</button>
        <button class="resume" title="Attach your tailored resume">Resume</button>
        <button class="undo" title="Undo the last fill" hidden>Undo</button>
        <button class="toggle" title="Hide the buttons" aria-label="Hide">–</button>
      </div>`;
    document.documentElement.appendChild(host);
    const el = root.querySelector('.bar');
    bar = { host, el };

    const actions = {
      app: chooseApplication,
      fill: fillVisible,
      draft: draftField,
      next: nextEmpty,
      resume: attachResume,
      undo: undoLast,
      toggle: () => {
        el.classList.toggle('collapsed');
        el.querySelector('.toggle').textContent = el.classList.contains(
          'collapsed'
        )
          ? 'L'
          : '–';
        placeBar();
      },
    };
    // Buttons act on click, not pointerdown, so a drag that starts on one
    // never presses it — see `dragged` below.
    let dragged = false;
    for (const [name, run] of Object.entries(actions)) {
      el.querySelector(`.${name}`).addEventListener('click', event => {
        event.preventDefault();
        if (dragged || !event.isTrusted) return;
        run();
      });
    }
    // Keep the field the person was in focused: pressing a button would
    // otherwise blur it, and "Draft field" needs to know which one it was.
    el.addEventListener('mousedown', event => event.preventDefault());

    // Dragging the bar anywhere; a press that barely moves is still a tap.
    const { isDrag, clampPosition, toStored, storageKey } =
      await lib('overlay');
    let start = null;
    el.addEventListener('pointerdown', event => {
      const rect = el.getBoundingClientRect();
      start = {
        x: event.clientX,
        y: event.clientY,
        left: rect.left,
        top: rect.top,
        id: event.pointerId,
      };
      dragged = false;
    });
    el.addEventListener('pointermove', event => {
      if (!start || event.pointerId !== start.id) return;
      const now = { x: event.clientX, y: event.clientY };
      if (!dragged && !isDrag(start, now)) return;
      if (!dragged) {
        dragged = true;
        el.setPointerCapture(event.pointerId);
      }
      const view = visual();
      const size = { width: el.offsetWidth, height: el.offsetHeight };
      const at = clampPosition(
        {
          x: start.left + now.x - start.x - view.left,
          y: start.top + now.y - start.y - view.top,
        },
        size,
        view
      );
      el.style.left = `${at.x + view.left}px`;
      el.style.top = `${at.y + view.top}px`;
      placePanel();
    });
    const end = event => {
      if (!start || event.pointerId !== start.id) return;
      start = null;
      if (!dragged) return;
      const view = visual();
      const size = { width: el.offsetWidth, height: el.offsetHeight };
      const rect = el.getBoundingClientRect();
      const stored = toStored(
        { x: rect.left - view.left, y: rect.top - view.top },
        size,
        view
      );
      chrome.storage.local
        .set({ [storageKey(location.hostname)]: stored })
        .catch(() => {});
      // The click that ends a drag lands after pointerup; let it see `dragged`.
      setTimeout(() => (dragged = false), 0);
    };
    el.addEventListener('pointerup', end);
    el.addEventListener('pointercancel', end);

    // The keyboard opening shrinks the visual viewport; follow it.
    window.visualViewport?.addEventListener('resize', placeBar);
    window.visualViewport?.addEventListener('scroll', placeBar);
    if (embedded) await measureFrame();
    showApplication();
    await placeBar();
    followFrame();
    // A fill that creates the bar has already pushed its undo step.
    el.querySelector('.undo').hidden = undoStack.length === 0;
  }

  /** Empty fields on screen, filled from what the candidate has already said. */
  async function fillVisible() {
    const { collectFields, isInViewport } = await fields();
    const view = await visibleArea();
    const onScreen = collectFields(document).filter(
      f => !f.filled && isInViewport(f.element, view)
    );
    if (!onScreen.length) {
      render({ title: 'Nothing empty on screen', items: [] });
      return;
    }
    noteSeen(onScreen);
    render({ title: `Filling ${onScreen.length}…` });
    const { planFill, fillSummary } = await lib('fill');
    let answers;
    try {
      const response = await send('answerQuestions', {
        mode: 'facts',
        questions: onScreen.map(f => ({
          label: f.label,
          type: f.type,
          options: f.options,
          autocomplete: f.autocomplete,
        })),
      });
      answers = response.answers || [];
    } catch (error) {
      render({ title: 'Lunaschal', error: error.message });
      return;
    }
    const { plan, needsYou } = planFill(onScreen, answers);
    const { undo, filled, missed } = applyPlan(onScreen, plan);
    missed.forEach(index => needsYou.push({ index, sensitive: false }));
    needsYou
      .map(n => onScreen[n.index].element)
      .filter(el => !fieldsModule.hasValue(el))
      .forEach(markNeedsYou);
    if (undo.length) undoStack.push(undo);
    await showBar();
    render({ title: fillSummary(filled.length, needsYou), items: [] });
    recordFilled(filled).catch(() => {});
  }

  /** One field, the one the person was last in, answered on request. */
  async function draftField() {
    const el =
      lastEditable && document.contains(lastEditable) ? lastEditable : null;
    if (!el || !el.matches?.('input, textarea, select')) {
      render({
        title: 'Lunaschal',
        error: 'Tap into a field first, then Draft field.',
      });
      return;
    }
    const { deriveLabel, classify, optionsFor, autocompleteOf } =
      await fields();
    const label = deriveLabel(el);
    if (!label) {
      render({
        title: 'Lunaschal',
        error: 'That field has no readable label.',
      });
      return;
    }
    const asked = currentValue({ element: el });
    render({ title: `Drafting “${label}”…` });
    try {
      const { answers } = await send('answerQuestions', {
        questions: [
          {
            label,
            type: classify(el),
            options: optionsFor(el),
            autocomplete: autocompleteOf(el),
          },
        ],
      });
      const answer = answers[0];
      if (!answer || answer.source === 'unanswered') {
        render({
          title: 'Lunaschal',
          error: answer?.sensitive
            ? 'This one is yours to answer. Lunaschal never guesses at identity or legal questions.'
            : 'No answer could be written for that.',
        });
        return;
      }
      // Asked for this field by name, so it may replace what is there, but
      // not what was typed while the draft was being written.
      const changed =
        currentValue({ element: el }) !== asked && fieldsModule.hasValue(el);
      const saved =
        !changed &&
        fillWithUndo({ element: el, label }, answer.answer, answer.source);
      if (!saved) {
        render({
          title: changed
            ? 'You typed here meanwhile, so this was not put in'
            : 'This field could not take the answer',
          items: [{ label, answer: answer.answer, source: answer.source }],
        });
        return;
      }
      undoStack.push([saved]);
      await showBar();
      render({
        title: 'Drafted — check it',
        items: [{ label, answer: answer.answer, source: answer.source }],
      });
      recordFilled([
        { label, answer: answer.answer, source: answer.source },
      ]).catch(() => {});
    } catch (error) {
      render({ title: 'Lunaschal', error: error.message });
    }
  }

  /** Scroll to the next empty field below the one in focus, and focus it. */
  async function nextEmpty() {
    const { collectFields } = await fields();
    const empty = collectFields(document).filter(f => !f.filled);
    if (!empty.length) {
      render({ title: 'Every field has something in it', items: [] });
      return;
    }
    const current =
      lastEditable && document.contains(lastEditable) ? lastEditable : null;
    const after = current
      ? empty.find(
          f =>
            current.compareDocumentPosition(f.element) &
            Node.DOCUMENT_POSITION_FOLLOWING
        )
      : null;
    const target = (after || empty[0]).element;
    target.scrollIntoView({ block: 'center', behavior: 'smooth' });
    target.focus({ preventScroll: true });
    lastEditable = target;
  }

  /** The same value, give or take how the page formats it ("+1 416…"). */
  function sameValue(a, b) {
    const bare = v =>
      String(v ?? '')
        .toLowerCase()
        .replace(/[^\p{L}\p{N}]+/gu, '');
    return bare(a) === bare(b);
  }

  function undoLast() {
    const batch = undoStack.pop();
    if (!batch) return;
    const undone = [];
    let kept = 0;
    for (const saved of batch.slice().reverse()) {
      // Changed since it was filled: that is the candidate's now.
      if (!sameValue(currentValue({ element: saved.el }), saved.after)) {
        kept += 1;
        continue;
      }
      const entry = filledBy.get(saved.el);
      restore(saved);
      // What Lunaschal filled is no longer in the form: go back to what was
      // known before, so a later save does not call the restored value the
      // candidate's edit, and tell the server, which recorded the fill.
      if (saved.prior) filledBy.set(saved.el, saved.prior);
      else filledBy.delete(saved.el);
      if (entry?.label)
        undone.push({
          label: entry.label,
          answer: saved.prior?.answer ?? '',
          source: saved.prior?.source ?? 'unanswered',
        });
    }
    recordFilled(undone).catch(() => {});
    if (bar) bar.el.querySelector('.undo').hidden = undoStack.length === 0;
    const count = batch.length - kept;
    render({
      title:
        `Undid ${count} field${count === 1 ? '' : 's'}` +
        (kept ? ` · kept ${kept} you changed` : ''),
      items: [],
    });
  }

  // ------------------------------------------------------------------------
  // Which application this is
  // ------------------------------------------------------------------------
  //
  // Asked as soon as the page opens, the posting as much as its form: the
  // posting's address is the one the server knows, and the steps after it
  // often are not. Shown in the bar, because everything filled is recorded
  // against it.

  let application = null;

  async function refreshApplication() {
    try {
      ({ application } = await send('status'));
    } catch {
      application = null;
    }
    showApplication();
  }

  function showApplication() {
    const chip = bar?.el.querySelector('.app');
    if (!chip) return;
    chip.textContent = application
      ? `${application.company || 'Unknown company'} · ${application.title || 'Untitled'}`
      : 'Choose application…';
    chip.classList.toggle('none', !application);
    placeBar();
  }

  /** Pick by hand, for a page no posting's address could be matched to. */
  async function chooseApplication() {
    render({ title: 'Loading applications…' });
    let applications;
    try {
      ({ applications } = await send('readyApplications'));
    } catch (error) {
      render({ title: 'Lunaschal', error: error.message });
      return;
    }
    if (!applications?.length) {
      render({
        title: 'Lunaschal',
        error: 'No application has a resume ready yet.',
      });
      return;
    }
    render({
      title: 'Which application is this?',
      list: true,
      actions: applications.map(a => ({
        label: `${a.company || 'Unknown company'} · ${a.title || 'Untitled'}`,
        onClick: async () => {
          try {
            await send('chooseApplication', { applicationId: a.id });
            await refreshApplication();
            render({ title: `Filling for ${a.company || a.title}` });
          } catch (error) {
            render({ title: 'Lunaschal', error: error.message });
          }
        },
      })),
    });
  }

  /**
   * Show the bar once the page has a form. Pages that build their form after
   * load (most ATSes are single-page apps) are polled for a few seconds.
   */
  async function showWhenThereIsAForm(attempt = 0) {
    const here = pageUrl();
    const { collectFields } = await fields();
    if (collectFields(document).length) {
      showBar();
    } else if (attempt < 10) {
      setTimeout(() => {
        if (pageUrl() === here) showWhenThereIsAForm(attempt + 1);
      }, 1000);
    }
  }

  // Most boards go from the posting to its form without loading a page.
  let seenUrl = null;
  function watchAddress() {
    if (pageUrl() === seenUrl) return;
    seenUrl = pageUrl();
    refreshApplication();
    showWhenThereIsAForm();
  }
  watchAddress();
  // Quiet for a minute and the page is not going anywhere: stop looking until
  // somebody touches it. Idle while hidden, so a backgrounded tab costs nothing.
  pollWhileActive(
    () => {
      const before = seenUrl;
      watchAddress();
      return seenUrl !== before;
    },
    1000,
    60,
    { watchDom: true }
  );

  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    const actions = {
      ping: () => ({ ok: true }),
      fillForm: () => {
        fillForm();
        return { ok: true };
      },
      answerFocused: () => {
        answerFocused();
        return { ok: true };
      },
      attachResume: () => {
        attachResume();
        return { ok: true };
      },
      insertDictation: () => ({ ok: insertDictation(message.text || '') }),
      showOverlay: () => {
        showBar();
        return { ok: true };
      },
      fillVisible: () => {
        fillVisible();
        return { ok: true };
      },
      undo: () => {
        undoLast();
        return { ok: true };
      },
    };
    const action = actions[message?.type];
    if (!action) return false;
    sendResponse(action());
    return false;
  });
})();
