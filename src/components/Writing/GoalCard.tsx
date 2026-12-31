import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../hooks/api';
import { goalAmount } from '../../lib/writingGoal';

/** The one writing goal across every book, its streak and the last two weeks. */
export function GoalCard() {
  const client = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [unit, setUnit] = useState<'words' | 'minutes'>('words');
  const [amount, setAmount] = useState('');
  const { data: goal } = useQuery({
    queryKey: ['writing', 'goal'],
    queryFn: () => api.writing.getGoal(),
    refetchInterval: 30_000,
  });
  const save = useMutation({
    mutationFn: (next: {
      unit: 'words' | 'minutes' | null;
      amount: number | null;
    }) => api.writing.setGoal(next.unit, next.amount),
    onSuccess: state => {
      client.setQueryData(['writing', 'goal'], state);
      setEditing(false);
    },
  });

  if (!goal) return null;
  const done = goalAmount(
    goal.unit ?? 'words',
    goal.todayWords,
    goal.todaySeconds
  );
  const open = () => {
    setUnit(goal.unit ?? 'words');
    setAmount(goal.amount ? String(goal.amount) : '');
    setEditing(true);
  };

  if (editing) {
    return (
      <form
        className="px-3 py-2 border-b border-white/10 flex flex-wrap items-center gap-2 text-xs"
        onSubmit={e => {
          e.preventDefault();
          const value = Number.parseInt(amount, 10);
          save.mutate(
            value > 0 ? { unit, amount: value } : { unit: null, amount: null }
          );
        }}
      >
        <input
          autoFocus
          inputMode="numeric"
          aria-label="Goal amount"
          placeholder="No goal"
          value={amount}
          onChange={e => setAmount(e.target.value)}
          className="w-20 px-2 py-1 rounded bg-white/5 border border-white/20 text-[var(--color-text)]"
        />
        <select
          aria-label="Goal unit"
          value={unit}
          onChange={e => setUnit(e.target.value as 'words' | 'minutes')}
          className="px-2 py-1 rounded bg-[var(--color-surface)] border border-white/20 text-[var(--color-text)]"
        >
          <option value="words">words a day</option>
          <option value="minutes">minutes a day</option>
        </select>
        <button type="submit" className="text-[var(--color-primary)]">
          Save
        </button>
        <button type="button" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </form>
    );
  }

  return (
    <button
      type="button"
      onClick={open}
      title="Change the writing goal"
      className="px-3 py-2 border-b border-white/10 text-left text-xs text-[var(--color-text-muted)]"
    >
      <div className="flex justify-between gap-2">
        <span>
          {goal.amount
            ? `${done.toLocaleString()} of ${goal.amount.toLocaleString()} ${goal.unit} today`
            : `${done.toLocaleString()} words today · set a goal`}
        </span>
        {goal.streak > 0 && <span>{goal.streak}-day streak</span>}
      </div>
      {goal.amount && (
        <>
          <div
            role="progressbar"
            aria-valuenow={Math.min(done, goal.amount)}
            aria-valuemax={goal.amount}
            className="mt-1 h-1 rounded bg-white/10 overflow-hidden"
          >
            <div
              className="h-full bg-[var(--color-primary)]"
              style={{ width: `${Math.min(100, (done / goal.amount) * 100)}%` }}
            />
          </div>
          <div className="mt-1 flex gap-1" aria-hidden>
            {goal.days.map(day => (
              <span
                key={day.day}
                title={day.day}
                className={`h-2 flex-1 rounded-sm ${day.met ? 'bg-[var(--color-primary)]' : 'bg-white/10'}`}
              />
            ))}
          </div>
        </>
      )}
    </button>
  );
}
