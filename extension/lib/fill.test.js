import { describe, expect, it } from 'vitest';
import {
  fillSummary,
  planFill,
  recordedSource,
  sourceToRecord,
} from './fill.js';

const field = (filled = false) => ({ filled });
const answer = (text, source = 'profile', extra = {}) => ({
  answer: text,
  source,
  ...extra,
});

describe('planFill', () => {
  it('fills only empty fields that have an answer', () => {
    const { plan, needsYou } = planFill(
      [field(), field(true), field(), field()],
      [
        answer('ada@example.com'),
        answer('Toronto'),
        answer('', 'unanswered'),
        answer('Two weeks', 'bank'),
      ]
    );
    expect(plan.map(p => p.index)).toEqual([0, 3]);
    expect(plan[1]).toEqual({ index: 3, answer: 'Two weeks', source: 'bank' });
    // The filled field is not "needs you" — it already has something in it.
    expect(needsYou).toEqual([{ index: 2, sensitive: false }]);
  });

  it('never overwrites what a person or the ATS put there, unless asked', () => {
    const fields = [field(true)];
    const answers = [answer('Ada')];
    expect(planFill(fields, answers).plan).toEqual([]);
    expect(planFill(fields, answers, { overwrite: true }).plan).toHaveLength(1);
  });

  it('carries the sensitive flag through so the overlay can say why', () => {
    const { needsYou } = planFill(
      [field()],
      [answer('', 'unanswered', { sensitive: true })]
    );
    expect(needsYou).toEqual([{ index: 0, sensitive: true }]);
  });

  it('tolerates a short answer list', () => {
    expect(planFill([field(), field()], [answer('a')]).plan).toHaveLength(1);
  });
});

describe('recordedSource', () => {
  const filled = { answer: 'Two weeks', source: 'generated' };

  it('keeps the source when the field still holds what was filled', () => {
    expect(recordedSource(filled, 'Two weeks')).toBe('generated');
    expect(recordedSource(filled, '  Two weeks ')).toBe('generated');
  });

  it('calls a changed answer the person’s own', () => {
    expect(recordedSource(filled, 'One month')).toBe('edited');
  });

  it('calls a field nothing filled typed, or unanswered if empty', () => {
    expect(recordedSource(undefined, 'they/them')).toBe('typed');
    expect(recordedSource(undefined, '')).toBe('unanswered');
    expect(recordedSource(filled, '')).toBe('unanswered');
  });
});

describe('fillSummary', () => {
  it('says what was filled and what is left', () => {
    expect(fillSummary(6, [])).toBe('Filled 6');
    expect(fillSummary(4, [{ sensitive: false }, { sensitive: true }])).toBe(
      'Filled 4 · 2 need you (1 only you can answer)'
    );
    expect(fillSummary(0, [{ sensitive: false }])).toBe(
      'Filled 0 · 1 needs you'
    );
  });
});

describe('sourceToRecord', () => {
  const filled = (text, source) => ({ answer: text, source });

  it('keeps what Lunaschal filled, as it was filled or edited', () => {
    expect(sourceToRecord(filled('Ontario', 'generated'), 'Ontario', '')).toBe(
      'generated'
    );
    expect(sourceToRecord(filled('Ontario', 'generated'), 'Quebec', '')).toBe(
      'edited'
    );
  });

  it('leaves out a field it never filled and nobody changed since', () => {
    // A Draft-field answer from elsewhere, the ATS's resume parse, a
    // preselected default: not known to be the candidate's words.
    expect(
      sourceToRecord(undefined, 'Parsed from resume', 'Parsed from resume')
    ).toBeNull();
    expect(sourceToRecord(undefined, 'No', 'No')).toBeNull();
    expect(sourceToRecord(undefined, '', '')).toBeNull();
  });

  it('records a change made after the fill saw the field as typed', () => {
    expect(sourceToRecord(undefined, 'My own words', '')).toBe('typed');
    expect(sourceToRecord(undefined, 'Yes', 'No')).toBe('typed');
  });
});
