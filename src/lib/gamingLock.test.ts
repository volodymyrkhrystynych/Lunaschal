import { describe, expect, it } from 'vitest';
import type { GamingStatus } from '../hooks/api';
import {
  acceptableReason,
  duration,
  exerciseLine,
  gamingSummary,
  toggleDay,
} from './gamingLock';

function status(over: Partial<GamingStatus> = {}): GamingStatus {
  return {
    day: '2026-11-11',
    applies: true,
    locked: true,
    unlockedAt: null,
    method: null,
    reason: null,
    ratingAtUnlock: null,
    workEnd: null,
    settings: { enabled: true, days: [0, 1, 2, 3, 4], patterns: ['steam'] },
    ...over,
  };
}

const session = {
  stopAt: '23:00',
  playedMinutes: 40,
  budgetMinutes: 120,
  capMinutes: 300,
  remainingMinutes: 80,
  limitedBy: 'time' as const,
  over: false,
  overReason: null,
  canExtend: true,
  extensions: 0,
};

describe('sessions', () => {
  it('reads time left and the stop time, as the phone does', () => {
    expect(
      gamingSummary(status({ locked: false, method: 'review', session }))
    ).toBe('1 h 20 m left · stop at 23:00');
    expect(
      gamingSummary(
        status({
          method: 'review',
          session: { ...session, over: true, overReason: 'time' },
        })
      )
    ).toBe('Game time used up (2 h)');
    expect(duration(45)).toBe('45 m');
    expect(duration(180)).toBe('3 h');
  });
});

describe('gamingSummary', () => {
  it('says off, not a lock day, or locked with the work end', () => {
    expect(
      gamingSummary(
        status({ settings: { enabled: false, days: [], patterns: [] } })
      )
    ).toBe('Off');
    expect(gamingSummary(status({ applies: false, locked: false }))).toBe(
      'Games are open'
    );
    expect(gamingSummary(status({ workday: false }))).toBe(
      'Locked until you tell the chat you want to play'
    );
    expect(gamingSummary(status({ workEnd: '17:30' }))).toBe(
      "Locked until you tell the chat you're done with work (work ends 17:30)"
    );
  });

  it('names how and when it was unlocked', () => {
    const at = new Date(2026, 10, 11, 18, 5).getTime() / 1000;
    expect(
      gamingSummary(
        status({
          locked: false,
          method: 'review',
          unlockedAt: at,
          workEnd: '17:00',
        })
      )
    ).toBe('Unlocked after the review at 18:05 · work ended 17:00');
    expect(
      gamingSummary(
        status({ locked: false, method: 'override', unlockedAt: at })
      )
    ).toBe('Unlocked without the review at 18:05');
  });
});

describe('override reason and weekdays', () => {
  it('needs ten characters of reason', () => {
    expect(acceptableReason('  bored   ')).toBe(false);
    expect(acceptableReason('Friends online for a raid')).toBe(true);
  });

  it('toggles a weekday and keeps the list sorted', () => {
    expect(toggleDay([0, 1, 4], 2)).toEqual([0, 1, 2, 4]);
    expect(toggleDay([0, 1, 4], 1)).toEqual([0, 4]);
  });
});

describe('exerciseLine', () => {
  const item = {
    name: 'push up',
    label: 'Push up',
    target: 10,
    done: 4,
    met: false,
  };
  it('shows reps done over the target', () => {
    expect(exerciseLine(item)).toBe('Push up 4/10');
  });
  it('caps what was done at the target', () => {
    expect(exerciseLine({ ...item, done: 14, met: true })).toBe(
      'Push up 10/10'
    );
  });
});
