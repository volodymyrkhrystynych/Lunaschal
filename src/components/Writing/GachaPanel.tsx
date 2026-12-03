import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type GachaFilters } from '../../hooks/api';
import { CATEGORY_LABELS, titleCase } from '../../lib/writingRolls';
import { RollList } from './RollList';

interface Props {
  projectId: string;
}

const FILTER_LABELS: Record<keyof GachaFilters, string> = {
  noNsfw: 'PG mode (no NSFW)',
  noTech: 'No sci-fi',
  noCharacterFamiliars: 'Classic familiars (no characters)',
};

/** The Chaos Gacha for one book: pick a ticket and a category, roll, keep or
 * reroll. Entries are Bronzdeck's (backend/writing/gacha_data/). */
export function GachaPanel({ projectId }: Props) {
  const queryClient = useQueryClient();
  const [tier, setTier] = useState('gold');
  const [category, setCategory] = useState('random');
  const key = ['writing', 'gacha', projectId];

  const { data } = useQuery({
    queryKey: key,
    queryFn: () => api.writing.gacha(projectId),
  });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: key });
    queryClient.invalidateQueries({
      queryKey: ['writing', 'project', projectId],
    });
  };

  const settings = useMutation({
    mutationFn: (body: {
      gachaEnabled?: boolean;
      gachaFilters?: GachaFilters;
    }) => api.writing.updateProject(projectId, body),
    onSuccess: refresh,
  });
  const roll = useMutation({
    mutationFn: () => api.writing.rollGacha(projectId, tier, category),
    onSuccess: refresh,
  });
  const reroll = useMutation({
    mutationFn: (id: string) => api.writing.reroll(projectId, id),
    onSuccess: refresh,
  });
  const note = useMutation({
    mutationFn: ({ id, text }: { id: string; text: string }) =>
      api.writing.noteRoll(projectId, id, text),
    onSuccess: refresh,
  });

  if (!data) return <div className="flex-1" />;
  const error = roll.error || reroll.error;
  const latest = roll.data;

  return (
    <div className="flex-1 overflow-y-auto p-4 space-y-4 max-w-3xl w-full mx-auto">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Chaos Gacha</h2>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={data.enabled}
            onChange={e => settings.mutate({ gachaEnabled: e.target.checked })}
            className="accent-[var(--color-primary)]"
          />
          On for this book
        </label>
      </div>
      {!data.enabled && (
        <p className="text-sm text-[var(--color-text-muted)]">
          While it is off, rolls still work but the book's discussions don't
          hear about them.
        </p>
      )}

      <div className="space-y-2">
        <div className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">
          Ticket
        </div>
        <div
          className="flex flex-wrap gap-1"
          role="radiogroup"
          aria-label="Ticket"
        >
          {data.tiers.map(t => (
            <button
              key={t.name}
              role="radio"
              aria-checked={tier === t.name}
              onClick={() => setTier(t.name)}
              className={`px-2.5 py-1 text-sm rounded border ${
                tier === t.name
                  ? 'border-current bg-white/10'
                  : 'border-white/10'
              }`}
              style={{ color: t.colour }}
              title={`Rarity ${t.min}–${t.max}, centred on ${t.avg}`}
            >
              {titleCase(t.name)}
            </button>
          ))}
        </div>
        <div className="text-xs uppercase tracking-wider text-[var(--color-text-muted)] pt-1">
          Category
        </div>
        <div
          className="flex flex-wrap gap-1"
          role="radiogroup"
          aria-label="Category"
        >
          {data.categories.map(c => (
            <button
              key={c}
              role="radio"
              aria-checked={category === c}
              onClick={() => setCategory(c)}
              className={`px-2.5 py-1 text-sm rounded border ${
                category === c
                  ? 'border-[var(--color-primary)] text-[var(--color-primary)] bg-[var(--color-primary)]/10'
                  : 'border-white/10 text-[var(--color-text)]'
              }`}
            >
              {CATEGORY_LABELS[c] ?? titleCase(c)}
              {data.counts[c] != null && (
                <span className="text-[var(--color-text-muted)]">
                  {' '}
                  {data.counts[c]}
                </span>
              )}
            </button>
          ))}
        </div>
        <button
          onClick={() => roll.mutate()}
          disabled={roll.isPending}
          className="mt-2 px-4 py-2 rounded bg-[var(--color-primary)] text-white font-semibold disabled:opacity-50"
        >
          Roll
        </button>
        {error && (
          <p className="text-sm text-red-400">
            {error instanceof Error ? error.message : 'Roll failed'}
          </p>
        )}
        {latest && (
          <p className="text-sm" aria-live="polite">
            Rolled{' '}
            <span
              className="font-semibold"
              style={{ color: latest.colour ?? undefined }}
            >
              {latest.name}
            </span>{' '}
            ({latest.rarityName} {latest.rarity?.toFixed(1)})
          </p>
        )}
      </div>

      <details>
        <summary className="text-xs text-[var(--color-text-muted)] cursor-pointer">
          Filters
        </summary>
        <div className="pt-2 space-y-1">
          {(Object.keys(FILTER_LABELS) as (keyof GachaFilters)[]).map(k => (
            <label key={k} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={!!data.filters[k]}
                onChange={e =>
                  settings.mutate({
                    gachaFilters: { ...data.filters, [k]: e.target.checked },
                  })
                }
                className="accent-[var(--color-primary)]"
              />
              {FILTER_LABELS[k]}
            </label>
          ))}
        </div>
      </details>

      <div className="space-y-2">
        <div className="text-xs uppercase tracking-wider text-[var(--color-text-muted)]">
          Rolled
        </div>
        <RollList
          kept={data.kept}
          rerolled={data.rerolled}
          onReroll={r => reroll.mutate(r.id)}
          onNote={(r, text) => note.mutate({ id: r.id, text })}
          rerolling={reroll.isPending}
        />
      </div>

      <p className="text-[11px] text-[var(--color-text-muted)]">
        {data.credit}
      </p>
    </div>
  );
}
