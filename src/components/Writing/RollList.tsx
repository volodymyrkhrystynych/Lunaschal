import { useState } from 'react';
import type { WritingRoll } from '../../hooks/api';
import { copyText, rollHeadline } from '../../lib/writingRolls';

interface Props {
  kept: WritingRoll[];
  rerolled: WritingRoll[];
  onReroll: (roll: WritingRoll) => void;
  onNote: (roll: WritingRoll, note: string) => void;
  rerolling?: boolean;
}

function RollCard({
  roll,
  onReroll,
  onNote,
  rerolling,
}: {
  roll: WritingRoll;
  onReroll?: () => void;
  onNote?: (note: string) => void;
  rerolling?: boolean;
}) {
  const [note, setNote] = useState(roll.note);
  return (
    <div
      className="rounded border border-white/10 p-3 space-y-1.5"
      data-roll={roll.id}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div
            className="font-semibold"
            style={roll.colour ? { color: roll.colour } : undefined}
          >
            {roll.name}
          </div>
          <div className="text-xs text-[var(--color-text-muted)]">
            {rollHeadline(roll)}
            {roll.rarity != null && ` · ${roll.rarity.toFixed(1)}`}
            {roll.tier && ` · ${roll.tier} ticket`}
          </div>
        </div>
        <div className="flex gap-1 shrink-0">
          <button
            onClick={() => navigator.clipboard?.writeText(copyText(roll))}
            className="text-xs px-2 py-1 rounded hover:bg-white/10 text-[var(--color-text-muted)]"
          >
            Copy
          </button>
          {onReroll && (
            <button
              onClick={onReroll}
              disabled={rerolling}
              className="text-xs px-2 py-1 rounded hover:bg-white/10 text-[var(--color-text-muted)] disabled:opacity-50"
            >
              Reroll
            </button>
          )}
        </div>
      </div>
      <p className="text-sm text-[var(--color-text)] whitespace-pre-wrap">
        {roll.description}
      </p>
      {onNote ? (
        <input
          value={note}
          onChange={e => setNote(e.target.value)}
          onBlur={() => note !== roll.note && onNote(note)}
          placeholder="Note (where it shows up in the story…)"
          aria-label={`Note on ${roll.name}`}
          className="w-full px-2 py-1 text-xs rounded bg-white/5 border border-white/10 text-[var(--color-text)] placeholder:text-[var(--color-text-muted)] focus:outline-none focus:border-[var(--color-primary)]"
        />
      ) : (
        roll.note && (
          <p className="text-xs text-[var(--color-text-muted)]">{roll.note}</p>
        )
      )}
    </div>
  );
}

/** What a book has rolled: the kept list, and the rerolled ones folded away
 * underneath — they no longer count, but what was turned down is part of the
 * story's history. */
export function RollList({
  kept,
  rerolled,
  onReroll,
  onNote,
  rerolling,
}: Props) {
  return (
    <div className="space-y-2">
      {kept.length === 0 && (
        <p className="text-sm text-[var(--color-text-muted)]">
          Nothing rolled yet.
        </p>
      )}
      {kept.map(roll => (
        <RollCard
          key={roll.id}
          roll={roll}
          onReroll={() => onReroll(roll)}
          onNote={note => onNote(roll, note)}
          rerolling={rerolling}
        />
      ))}
      {rerolled.length > 0 && (
        <details className="pt-2">
          <summary className="text-xs text-[var(--color-text-muted)] cursor-pointer">
            Rerolled ({rerolled.length})
          </summary>
          <div className="space-y-2 pt-2 opacity-60">
            {rerolled.map(roll => (
              <RollCard key={roll.id} roll={roll} />
            ))}
          </div>
        </details>
      )}
    </div>
  );
}
