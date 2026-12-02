import { describe, expect, it } from 'vitest';
import type { WritingRoll } from '../hooks/api';
import { copyText, domains, rollHeadline, signed } from './writingRolls';

const roll = (over: Partial<WritingRoll> = {}): WritingRoll => ({
  id: 'r1',
  system: 'gacha',
  category: 'skill',
  requestedCategory: 'random',
  tier: 'gold',
  name: 'Iaijutsu',
  rarity: 3.4,
  rarityName: 'Rare',
  colour: '#11d939',
  cost: null,
  description: 'A refined blade art.',
  entryId: null,
  note: '',
  rerolledAt: null,
  replacedBy: null,
  createdAt: '',
  ...over,
});

describe('writingRolls', () => {
  it('heads a gacha roll with its rarity and category', () => {
    expect(rollHeadline(roll())).toBe('Rare Skill');
  });

  it('heads a grimoire roll with its domain and cost', () => {
    expect(
      rollHeadline(roll({ system: 'grimoire', category: 'Water', cost: 50 }))
    ).toBe('Water · 50 pts');
    expect(
      rollHeadline(roll({ system: 'grimoire', category: '', cost: 5 }))
    ).toBe('5 pts');
  });

  it('copies in the original app’s shape', () => {
    expect(copyText(roll())).toBe(
      '[Iaijutsu]\n|Rarity: Rare Skill|\nA refined blade art.'
    );
  });

  it('signs a bonus and says nothing for zero', () => {
    expect(signed(50)).toBe('+50');
    expect(signed(-20)).toBe('−20');
    expect(signed(0)).toBe('');
  });

  it('lists each domain once, skipping blanks', () => {
    expect(
      domains([
        { domain: 'Water' },
        { domain: '' },
        { domain: 'Light' },
        { domain: 'Water ' },
      ])
    ).toEqual(['Water', 'Light']);
  });
});
