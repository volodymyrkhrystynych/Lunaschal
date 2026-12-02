import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type GrimoireEntry } from '../../hooks/api';
import { signed } from '../../lib/writingRolls';
import { RollList } from './RollList';

interface Props {
  projectId: string;
}

const input =
  'px-2 py-1 text-sm rounded bg-white/5 border border-white/20 text-[var(--color-text)] placeholder:text-[var(--color-text-muted)] focus:outline-none focus:border-[var(--color-primary)]';

function EntryRow({
  entry,
  onSave,
  onDelete,
}: {
  entry: GrimoireEntry;
  onSave: (data: Partial<GrimoireEntry>) => void;
  onDelete: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(entry);
  if (!editing)
    return (
      <div className="group flex items-start gap-2 py-1">
        <div className="flex-1 min-w-0">
          <span className="text-sm font-medium">{entry.name}</span>
          <span className="text-xs text-[var(--color-text-muted)]">
            {' '}
            {[entry.domain, `${entry.cost} pts`].filter(Boolean).join(' · ')}
          </span>
          {entry.description && (
            <p className="text-xs text-[var(--color-text-muted)] line-clamp-2">
              {entry.description}
            </p>
          )}
        </div>
        <button
          onClick={() => setEditing(true)}
          className="text-xs px-1.5 rounded hover:bg-white/10 text-[var(--color-text-muted)]"
        >
          Edit
        </button>
        <button
          onClick={() => confirm(`Delete "${entry.name}"?`) && onDelete()}
          className="text-xs px-1.5 rounded hover:bg-white/10 text-[var(--color-text-muted)] hover:text-red-400"
          title="Delete entry"
        >
          ✕
        </button>
      </div>
    );
  return (
    <div className="space-y-1 py-1">
      <div className="flex gap-1">
        <input
          className={`${input} flex-1 min-w-0`}
          value={draft.name}
          onChange={e => setDraft({ ...draft, name: e.target.value })}
          aria-label="Entry name"
        />
        <input
          className={`${input} w-28`}
          value={draft.domain}
          onChange={e => setDraft({ ...draft, domain: e.target.value })}
          placeholder="Domain"
          aria-label="Entry domain"
        />
        <input
          className={`${input} w-20`}
          type="number"
          min={0}
          value={draft.cost}
          onChange={e =>
            setDraft({ ...draft, cost: Number(e.target.value) || 0 })
          }
          aria-label="Entry cost"
        />
      </div>
      <textarea
        className={`${input} w-full`}
        rows={2}
        value={draft.description}
        onChange={e => setDraft({ ...draft, description: e.target.value })}
        aria-label="Entry description"
      />
      <div className="flex gap-1">
        <button
          onClick={() => {
            onSave({
              name: draft.name,
              domain: draft.domain,
              cost: draft.cost,
              description: draft.description,
            });
            setEditing(false);
          }}
          className="text-xs px-2 py-1 rounded bg-[var(--color-primary)]/20 text-[var(--color-primary)]"
        >
          Save
        </button>
        <button
          onClick={() => {
            setDraft(entry);
            setEditing(false);
          }}
          className="text-xs px-2 py-1 rounded hover:bg-white/10"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}

/** The Celestial Grimoire for one book: points from the words written, spent
 * on rolls from the author's own list (backend/writing/rolls.py). */
export function GrimoirePanel({ projectId }: Props) {
  const queryClient = useQueryClient();
  const key = ['writing', 'grimoire', projectId];
  const [domain, setDomain] = useState('');
  const [listOpen, setListOpen] = useState(false);
  const [search, setSearch] = useState('');
  const [sheetUrl, setSheetUrl] = useState('');
  const [adding, setAdding] = useState({
    name: '',
    domain: '',
    cost: 100,
    description: '',
  });

  const { data } = useQuery({
    queryKey: key,
    queryFn: () => api.writing.grimoire(projectId),
  });
  // The entries are their own request, made only while the list is open: an
  // imported compendium is thousands of them, and a roll needs none.
  const entries = useQuery({
    queryKey: [...key, 'entries'],
    queryFn: () => api.writing.grimoireEntries(projectId),
    enabled: listOpen,
  });
  const refresh = () => {
    queryClient.invalidateQueries({ queryKey: key });
    queryClient.invalidateQueries({
      queryKey: ['writing', 'project', projectId],
    });
  };
  const settings = useMutation({
    mutationFn: (body: {
      grimoireEnabled?: boolean;
      grimoirePointsPer1000?: number;
      grimoireBonusPoints?: number;
    }) => api.writing.updateProject(projectId, body),
    onSuccess: refresh,
  });
  const roll = useMutation({
    mutationFn: () => api.writing.rollGrimoire(projectId, domain),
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
  const create = useMutation({
    mutationFn: () => api.writing.createGrimoireEntry(projectId, adding),
    onSuccess: () => {
      setAdding({
        name: '',
        domain: adding.domain,
        cost: adding.cost,
        description: '',
      });
      refresh();
    },
  });
  const update = useMutation({
    mutationFn: ({
      id,
      data: body,
    }: {
      id: string;
      data: Partial<GrimoireEntry>;
    }) => api.writing.updateGrimoireEntry(projectId, id, body),
    onSuccess: refresh,
  });
  const importSheet = useMutation({
    mutationFn: () => api.writing.importGrimoire(projectId, sheetUrl.trim()),
    onSuccess: refresh,
  });
  const remove = useMutation({
    mutationFn: (id: string) => api.writing.deleteGrimoireEntry(projectId, id),
    onSuccess: refresh,
  });

  if (!data) return <div className="flex-1" />;
  const p = data.points;
  const error = roll.error || reroll.error || create.error;
  const needle = search.trim().toLowerCase();
  const shown = (entries.data?.entries ?? []).filter(
    e =>
      !needle ||
      e.name.toLowerCase().includes(needle) ||
      e.domain.toLowerCase().includes(needle)
  );

  return (
    <div className="flex-1 overflow-y-auto p-4 space-y-4 max-w-3xl w-full mx-auto">
      <div className="flex items-center justify-between gap-2">
        <h2 className="text-lg font-semibold">Celestial Grimoire</h2>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={data.enabled}
            onChange={e =>
              settings.mutate({ grimoireEnabled: e.target.checked })
            }
            className="accent-[var(--color-primary)]"
          />
          On for this book
        </label>
      </div>

      <div className="rounded border border-white/10 p-3 space-y-2">
        <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1">
          <span
            className="text-2xl font-semibold"
            data-testid="grimoire-available"
          >
            {p.available.toLocaleString()}
          </span>
          <span className="text-sm text-[var(--color-text-muted)]">
            points available
          </span>
          <span className="text-sm text-[var(--color-text-muted)]">
            {p.earned.toLocaleString()} earned · {p.spent.toLocaleString()}{' '}
            spent
          </span>
        </div>
        <div className="text-xs text-[var(--color-text-muted)]">
          {p.words.toLocaleString()} words in the story
          {p.bonus ? ` · bonus ${signed(p.bonus)}` : ''}
        </div>
        <div className="flex flex-wrap gap-3 text-sm">
          <label className="flex items-center gap-1">
            <input
              key={`rate-${p.rate}`}
              type="number"
              min={0}
              defaultValue={p.rate}
              onBlur={e => {
                const v = Math.max(0, Math.round(Number(e.target.value) || 0));
                if (v !== p.rate) settings.mutate({ grimoirePointsPer1000: v });
              }}
              aria-label="Points per 1000 words"
              className={`${input} w-20`}
            />
            points per 1000 words
          </label>
          <label className="flex items-center gap-1">
            Bonus
            <input
              key={`bonus-${p.bonus}`}
              type="number"
              defaultValue={p.bonus}
              onBlur={e => {
                const v = Math.round(Number(e.target.value) || 0);
                if (v !== p.bonus) settings.mutate({ grimoireBonusPoints: v });
              }}
              aria-label="Bonus points"
              className={`${input} w-20`}
            />
          </label>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <select
          value={domain}
          onChange={e => setDomain(e.target.value)}
          aria-label="Domain"
          className={input}
        >
          <option value="">Any domain</option>
          {data.domains.map(d => (
            <option key={d.name} value={d.name}>
              {d.name} ({d.count})
            </option>
          ))}
        </select>
        <button
          onClick={() => roll.mutate()}
          disabled={roll.isPending}
          className="px-4 py-2 rounded bg-[var(--color-primary)] text-white font-semibold disabled:opacity-50"
        >
          Roll
        </button>
      </div>
      {error && (
        <p className="text-sm text-red-400">
          {error instanceof Error ? error.message : 'Roll failed'}
        </p>
      )}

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

      <details
        open={listOpen}
        onToggle={e => setListOpen((e.target as HTMLDetailsElement).open)}
      >
        <summary className="text-xs uppercase tracking-wider text-[var(--color-text-muted)] cursor-pointer">
          Entries ({data.entryCount.toLocaleString()})
        </summary>
        <div className="pt-2 space-y-1">
          <div className="flex gap-1">
            <input
              className={`${input} flex-1 min-w-0`}
              value={sheetUrl}
              onChange={e => setSheetUrl(e.target.value)}
              placeholder="Your copy of the sheet (optional)"
              aria-label="Compendium sheet link"
            />
            <button
              onClick={() => importSheet.mutate()}
              disabled={importSheet.isPending}
              className="text-sm px-3 py-1 rounded bg-[var(--color-primary)]/20 text-[var(--color-primary)] disabled:opacity-50 whitespace-nowrap"
            >
              {importSheet.isPending ? 'Importing…' : 'Import compendium'}
            </button>
          </div>
          {importSheet.data && (
            <p className="text-xs text-[var(--color-text-muted)]">
              Added {importSheet.data.added.toLocaleString()} perks
              {importSheet.data.skipped
                ? ` (${importSheet.data.skipped.toLocaleString()} already here)`
                : ''}
              .
            </p>
          )}
          {importSheet.error && (
            <p className="text-xs text-red-400">
              {importSheet.error instanceof Error
                ? importSheet.error.message
                : 'Import failed'}
            </p>
          )}
          <p className="text-xs text-[var(--color-text-muted)]">
            {data.importCredit}
          </p>
        </div>
        {data.entryCount > 20 && (
          <input
            className={`${input} w-full mt-2`}
            value={search}
            onChange={e => setSearch(e.target.value)}
            placeholder="Find an entry"
            aria-label="Find an entry"
          />
        )}
        <div className="pt-2 divide-y divide-white/5">
          {shown.slice(0, 200).map(entry => (
            <EntryRow
              key={entry.id}
              entry={entry}
              onSave={body => update.mutate({ id: entry.id, data: body })}
              onDelete={() => remove.mutate(entry.id)}
            />
          ))}
          {shown.length > 200 && (
            <p className="py-1 text-xs text-[var(--color-text-muted)]">
              Showing 200 of {shown.length.toLocaleString()} — narrow it with
              Find.
            </p>
          )}
        </div>
        <div className="pt-3 space-y-1">
          <div className="flex gap-1">
            <input
              className={`${input} flex-1 min-w-0`}
              value={adding.name}
              onChange={e => setAdding({ ...adding, name: e.target.value })}
              placeholder="New entry"
              aria-label="New entry name"
            />
            <input
              className={`${input} w-28`}
              value={adding.domain}
              onChange={e => setAdding({ ...adding, domain: e.target.value })}
              placeholder="Domain"
              aria-label="New entry domain"
            />
            <input
              className={`${input} w-20`}
              type="number"
              min={0}
              value={adding.cost}
              onChange={e =>
                setAdding({ ...adding, cost: Number(e.target.value) || 0 })
              }
              aria-label="New entry cost"
            />
          </div>
          <textarea
            className={`${input} w-full`}
            rows={2}
            value={adding.description}
            onChange={e =>
              setAdding({ ...adding, description: e.target.value })
            }
            placeholder="What it does"
            aria-label="New entry description"
          />
          <button
            onClick={() => adding.name.trim() && create.mutate()}
            disabled={!adding.name.trim() || create.isPending}
            className="text-sm px-3 py-1 rounded bg-[var(--color-primary)]/20 text-[var(--color-primary)] disabled:opacity-50"
          >
            Add entry
          </button>
        </div>
      </details>
    </div>
  );
}
