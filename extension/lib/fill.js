/**
 * Deciding what a fill may touch, and what to call what ended up in a field.
 *
 * Pure: no DOM writes, no `chrome.*`, so Vitest drives it directly. The content
 * script reads the page into plain objects, asks these, and acts on the answer.
 */

/**
 * Which answers to put into which fields.
 *
 * A field that already holds something is left alone: the candidate typed it,
 * or the ATS filled it from the uploaded resume, and either way it is more
 * likely right than a profile lookup. Only `overwrite` (one field the person
 * explicitly asked to redo) gets past that. An unanswered question is never
 * filled with a blank.
 *
 * `fields[i]` and `answers[i]` describe the same question.
 */
export function planFill(fields, answers, { overwrite = false } = {}) {
  const plan = [];
  const needsYou = [];
  answers.forEach((answer, index) => {
    const field = fields[index];
    if (!field) return;
    if (!answer || answer.source === 'unanswered' || !answer.answer) {
      needsYou.push({ index, sensitive: Boolean(answer?.sensitive) });
      return;
    }
    if (field.filled && !overwrite) return;
    plan.push({ index, answer: answer.answer, source: answer.source });
  });
  return { plan, needsYou };
}

/**
 * What a recorded answer's source should say, judged from the field as it is
 * now. A filled answer the person then changed is theirs ('edited'); a field
 * nothing filled is theirs too ('typed'). The server reuses only those two (and
 * profile/bank answers) on later forms, so a model draft that went in untouched
 * stays a draft rather than turning into a "saved answer".
 */
export function recordedSource(filled, current) {
  const now = String(current ?? '').trim();
  if (!filled) return now ? 'typed' : 'unanswered';
  if (now !== String(filled.answer ?? '').trim())
    return now ? 'edited' : 'unanswered';
  return filled.source;
}

/**
 * The source to record for one field when the form's answers are saved, or
 * null to leave the field out.
 *
 * `filled` is what Lunaschal put there (this fill, or an earlier Fill visible
 * or Draft field), read back from the field right after it went in. A field
 * nothing filled could hold anything: the ATS's parse of the resume, a
 * dropdown's preselected default, a draft from somewhere else, or the
 * candidate's own typing from before the fill saw it. None of those is known
 * to be the candidate's words, so they are not recorded. Only a change made
 * after the fill first saw the field is, and that is 'typed'.
 */
export function sourceToRecord(filled, current, firstSeen) {
  if (filled) return recordedSource(filled, current);
  const now = String(current ?? '').trim();
  if (!now || now === String(firstSeen ?? '').trim()) return null;
  return 'typed';
}

/** "Filled 6 · 2 need you", the line the overlay shows after a fill. */
export function fillSummary(filledCount, needsYou) {
  const parts = [`Filled ${filledCount}`];
  if (needsYou.length) {
    const sensitive = needsYou.filter(n => n.sensitive).length;
    parts.push(
      `${needsYou.length} need${needsYou.length === 1 ? 's' : ''} you` +
        (sensitive ? ` (${sensitive} only you can answer)` : '')
    );
  }
  return parts.join(' · ');
}
