// @vitest-environment jsdom
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import {
  api,
  type GachaState,
  type GrimoireState,
  type WritingRoll,
} from '../../hooks/api';
import { GachaPanel } from './GachaPanel';
import { GrimoirePanel } from './GrimoirePanel';

vi.mock('../../hooks/api', () => ({
  api: {
    writing: {
      gacha: vi.fn(),
      rollGacha: vi.fn(),
      grimoire: vi.fn(),
      grimoireEntries: vi.fn(),
      importGrimoire: vi.fn(),
      rollGrimoire: vi.fn(),
      reroll: vi.fn(),
      noteRoll: vi.fn(),
      updateProject: vi.fn(),
      createGrimoireEntry: vi.fn(),
      updateGrimoireEntry: vi.fn(),
      deleteGrimoireEntry: vi.fn(),
    },
  },
}));

const roll = (over: Partial<WritingRoll> = {}): WritingRoll => ({
  id: 'r1',
  system: 'gacha',
  category: 'skill',
  requestedCategory: 'skill',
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

const gacha = (over: Partial<GachaState> = {}): GachaState => ({
  enabled: true,
  filters: { noNsfw: false, noTech: false, noCharacterFamiliars: false },
  tiers: [
    { name: 'bronze', min: 0.1, avg: 1.3, max: 3.3, colour: '#9c7e5a' },
    { name: 'gold', min: 1.5, avg: 3.3, max: 5.3, colour: '#11d939' },
  ],
  categories: ['ability', 'skill', 'random'],
  counts: { ability: 1383, skill: 302 },
  credit: 'Chaos Gacha entries by Bronzdeck',
  kept: [roll()],
  rerolled: [
    roll({
      id: 'r0',
      name: 'Intermediate Cooking',
      rerolledAt: 1,
      replacedBy: 'r1',
    }),
  ],
  ...over,
});

const grimoire = (over: Partial<GrimoireState> = {}): GrimoireState => ({
  enabled: true,
  points: {
    words: 3000,
    rate: 100,
    bonus: 0,
    earned: 300,
    spent: 50,
    available: 250,
  },
  domains: [
    { name: 'Water', count: 1 },
    { name: 'Cosmic', count: 1 },
  ],
  entryCount: 2,
  importSource: 'https://docs.google.com/spreadsheets/d/x/edit',
  importCredit: 'Celestial Grimoire compendium by DeAD Scholar',
  kept: [
    roll({
      system: 'grimoire',
      name: 'Tidecalling',
      category: 'Water',
      cost: 50,
      rarity: null,
      rarityName: null,
      colour: null,
      tier: null,
    }),
  ],
  rerolled: [],
  ...over,
});

function wrap(node: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>{node}</QueryClientProvider>
  );
}

beforeEach(() => {
  vi.mocked(api.writing.gacha).mockResolvedValue(gacha());
  vi.mocked(api.writing.grimoire).mockResolvedValue(grimoire());
  vi.mocked(api.writing.grimoireEntries).mockResolvedValue({
    entries: [
      {
        id: 'e1',
        name: 'Tidecalling',
        domain: 'Water',
        cost: 50,
        description: '',
        position: 0,
      },
    ],
  });
  vi.mocked(api.writing.importGrimoire).mockReset();
  vi.mocked(api.writing.rollGacha).mockReset();
  vi.mocked(api.writing.rollGrimoire).mockReset();
  vi.mocked(api.writing.reroll).mockReset();
  vi.mocked(api.writing.updateProject).mockResolvedValue({ success: true });
});

describe('GachaPanel', () => {
  it('rolls with the chosen ticket and category', async () => {
    vi.mocked(api.writing.rollGacha).mockResolvedValue(
      roll({ id: 'r2', name: 'Adept Cooking' })
    );
    wrap(<GachaPanel projectId="p1" />);
    fireEvent.click(await screen.findByRole('radio', { name: 'Bronze' }));
    fireEvent.click(screen.getByRole('radio', { name: /Ability/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Roll' }));
    await waitFor(() =>
      expect(api.writing.rollGacha).toHaveBeenCalledWith(
        'p1',
        'bronze',
        'ability'
      )
    );
    expect(await screen.findByText('Adept Cooking')).not.toBeNull();
  });

  it('keeps rerolled results folded away as history', async () => {
    wrap(<GachaPanel projectId="p1" />);
    expect(await screen.findByText('Iaijutsu')).not.toBeNull();
    expect(screen.getByText('Rerolled (1)')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Reroll' }));
    await waitFor(() =>
      expect(api.writing.reroll).toHaveBeenCalledWith('p1', 'r1')
    );
  });

  it('credits the lists and switches the book on and off', async () => {
    wrap(<GachaPanel projectId="p1" />);
    expect(await screen.findByText(/Bronzdeck/)).not.toBeNull();
    fireEvent.click(screen.getByLabelText('On for this book'));
    await waitFor(() =>
      expect(api.writing.updateProject).toHaveBeenCalledWith('p1', {
        gachaEnabled: false,
      })
    );
  });
});

describe('GrimoirePanel', () => {
  it('shows the points and rolls within a domain', async () => {
    vi.mocked(api.writing.rollGrimoire).mockResolvedValue(
      roll({ system: 'grimoire' })
    );
    wrap(<GrimoirePanel projectId="p1" />);
    expect((await screen.findByTestId('grimoire-available')).textContent).toBe(
      '250'
    );
    expect(screen.getByText(/300 earned · 50 spent/)).not.toBeNull();
    fireEvent.change(screen.getByLabelText('Domain'), {
      target: { value: 'Water' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Roll' }));
    await waitFor(() =>
      expect(api.writing.rollGrimoire).toHaveBeenCalledWith('p1', 'Water')
    );
  });

  it('saves a new rate on blur', async () => {
    wrap(<GrimoirePanel projectId="p1" />);
    const rate = await screen.findByLabelText('Points per 1000 words');
    fireEvent.change(rate, { target: { value: '250' } });
    fireEvent.blur(rate);
    await waitFor(() =>
      expect(api.writing.updateProject).toHaveBeenCalledWith('p1', {
        grimoirePointsPer1000: 250,
      })
    );
  });

  it('shows why a roll was refused', async () => {
    vi.mocked(api.writing.rollGrimoire).mockRejectedValue(
      new Error('Not enough points: 250 available, the cheapest costs 600')
    );
    wrap(<GrimoirePanel projectId="p1" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Roll' }));
    expect(await screen.findByText(/Not enough points/)).not.toBeNull();
  });

  it('reads the entries only once the list is opened', async () => {
    wrap(<GrimoirePanel projectId="p1" />);
    const summary = await screen.findByText('Entries (2)');
    expect(screen.getByRole('option', { name: 'Water (1)' })).not.toBeNull();
    expect(api.writing.grimoireEntries).not.toHaveBeenCalled();
    const details = summary.closest('details') as HTMLDetailsElement;
    details.open = true;
    fireEvent(details, new Event('toggle'));
    expect(await screen.findByText('Tidecalling')).not.toBeNull();
    expect(api.writing.grimoireEntries).toHaveBeenCalledWith('p1');
  });

  it('imports the compendium, from a copy when one is pasted', async () => {
    vi.mocked(api.writing.importGrimoire).mockResolvedValue({
      added: 2368,
      skipped: 1,
      total: 2369,
    });
    wrap(<GrimoirePanel projectId="p1" />);
    const summary = await screen.findByText('Entries (2)');
    const details = summary.closest('details') as HTMLDetailsElement;
    details.open = true;
    fireEvent(details, new Event('toggle'));
    fireEvent.change(screen.getByLabelText('Compendium sheet link'), {
      target: { value: ' https://docs.google.com/spreadsheets/d/mine/edit ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Import compendium' }));
    expect(await screen.findByText(/Added 2,368 perks/)).not.toBeNull();
    expect(api.writing.importGrimoire).toHaveBeenCalledWith(
      'p1',
      'https://docs.google.com/spreadsheets/d/mine/edit'
    );
    expect(screen.getByText(/DeAD Scholar/)).not.toBeNull();
  });
});
