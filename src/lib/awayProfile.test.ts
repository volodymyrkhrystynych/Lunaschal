import { describe, it, expect } from 'vitest';
import {
  parseMinutes,
  presenceSummary,
  profileSummary,
  relativeTime,
} from './awayProfile';

describe('awayProfile', () => {
  it('formats relative times', () => {
    expect(relativeTime(null, 1000)).toBe('unknown');
    expect(relativeTime(990, 1000)).toBe('just now');
    expect(relativeTime(1000 - 720, 1000)).toBe('12 min ago');
    expect(relativeTime(1000 - 3 * 3600, 1000)).toBe('3 h ago');
    expect(relativeTime(1000 - 3 * 86400, 1000)).toBe('3 d ago');
  });

  it('summarises the applied profile', () => {
    const base = {
      applied: 'away' as const,
      appliedAt: 280,
      pendingSince: null,
      homeModel: null,
      closedApps: [],
      lastError: null,
    };
    expect(profileSummary(base, 1000)).toBe('Away since 12 min ago');
    expect(
      profileSummary({ ...base, applied: 'home', appliedAt: null }, 1)
    ).toBe('Home');
  });

  it('summarises presence', () => {
    expect(presenceSummary({ state: 'home', reason: '', at: 1 })).toBe(
      'At home'
    );
    expect(
      presenceSummary({ state: 'unknown', reason: 'no recent fix', at: null })
    ).toBe('Unknown (no recent fix)');
  });

  it('parses minutes within 1..1440 only', () => {
    expect(parseMinutes('30')).toBe(30);
    expect(parseMinutes('0')).toBeNull();
    expect(parseMinutes('1441')).toBeNull();
    expect(parseMinutes('')).toBeNull();
    expect(parseMinutes('2.5')).toBeNull();
  });
});
