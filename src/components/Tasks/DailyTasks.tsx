import { useState } from 'react';
import { useDraftState } from '@/hooks/useDraftState';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, DailyTask } from '../../hooks/api';
import { InlineEditableText } from '../InlineEditableText';
import { localDayKey } from '@/lib/dates';
import { recentDays, streakLabel } from '@/lib/habits';

/** Mirrors MAX_TASKS in backend/routes/tasks.py. */
export const MAX_DAILY_TASKS = 10;

interface DailyTasksProps {
  tasks: DailyTask[];
  isLoading: boolean;
  selectedId: string | null;
  itemNavActive: boolean;
  sectionFocused: boolean;
  /** Owned by TasksSection and shared with the to-do list below — one toggle
   *  for the whole card, not one per list. */
  showDelete: boolean;
  /** Null when there is nothing on either list to delete, which is when the
   *  toggle would be a button that does nothing. */
  onToggleDelete: (() => void) | null;
}

export function DailyTasks({
  tasks,
  isLoading,
  selectedId,
  itemNavActive,
  sectionFocused,
  showDelete,
  onToggleDelete,
}: DailyTasksProps) {
  const [newTitle, setNewTitle] = useDraftState('daily-task:new', '');
  const [showAdd, setShowAdd] = useDraftState('daily-task:adding', false);
  const [editingId, setEditingId] = useDraftState<string | null>(
    'daily-task:editing',
    null
  );
  const queryClient = useQueryClient();

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['tasks'] });

  // Completing or deleting a daily task drops a notification in the Journal feed.
  const invalidateEvents = () =>
    queryClient.invalidateQueries({ queryKey: ['taskEvents'] });

  const createTask = useMutation({
    mutationFn: (title: string) => api.tasks.create(title),
    onSuccess: () => {
      invalidate();
      setNewTitle('');
      setShowAdd(false);
    },
  });

  const updateTask = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      api.tasks.update(id, title),
    onSuccess: () => {
      invalidate();
      setEditingId(null);
    },
  });

  const reorderTasks = useMutation({
    mutationFn: (order: string[]) => api.tasks.reorder(order),
    onSuccess: invalidate,
  });

  const deleteTask = useMutation({
    mutationFn: (id: string) => api.tasks.remove(id),
    onSuccess: () => {
      invalidate();
      invalidateEvents();
    },
  });

  const toggleComplete = useMutation({
    mutationFn: ({ id, done }: { id: string; done: boolean }) =>
      done ? api.tasks.uncomplete(id) : api.tasks.complete(id),
    onSuccess: () => {
      invalidate();
      invalidateEvents();
    },
  });

  const moveTask = (index: number, direction: -1 | 1) => {
    const swapped = [...tasks];
    const target = index + direction;
    if (target < 0 || target >= swapped.length) return;
    [swapped[index], swapped[target]] = [swapped[target], swapped[index]];
    reorderTasks.mutate(swapped.map(t => t.id));
  };

  const startEdit = (task: DailyTask) => {
    setEditingId(task.id);
  };

  const today = localDayKey();

  return (
    <div>
      <div className="flex items-baseline justify-between gap-2 mb-3">
        <h2
          className={`text-lg font-semibold text-[var(--color-text)] ${
            sectionFocused
              ? 'px-2 -mx-2 rounded ring-1 ring-[var(--color-primary)]'
              : ''
          }`}
        >
          Habits
        </h2>
        {/* This row is the card's top-right corner, so the delete toggle lives
            here the way the workout log's does — it governs the whole card,
            to-dos included, not just the four rows below it. */}
        <div className="flex items-center gap-2">
          {tasks.length < MAX_DAILY_TASKS && !showAdd && (
            <button
              onClick={() => setShowAdd(true)}
              className="text-sm px-3 py-1.5 rounded border border-white/20 text-[var(--color-text)] hover:bg-white/10 transition-colors"
            >
              + Add habit
            </button>
          )}
          {onToggleDelete && (
            <button
              type="button"
              onClick={onToggleDelete}
              title={showDelete ? 'Hide delete buttons' : 'Show delete buttons'}
              className={`px-2.5 py-1 text-sm border rounded-lg transition-colors ${
                showDelete
                  ? 'border-red-400/50 text-red-400 bg-red-500/10'
                  : 'border-white/20 text-[var(--color-text-muted)] hover:bg-white/10'
              }`}
            >
              🗑
            </button>
          )}
        </div>
      </div>

      {isLoading && (
        <div className="text-[var(--color-text-muted)] text-sm">Loading…</div>
      )}

      <div className="space-y-2">
        {tasks.map((task, index) => (
          <div
            key={task.id}
            id={`todo-row-${task.id}`}
            className={`flex items-center gap-3 p-3 rounded-lg border transition-colors ${
              task.done
                ? 'border-white/5 bg-white/3 opacity-60'
                : 'border-white/10 bg-[var(--color-surface)]'
            } ${
              itemNavActive && selectedId === task.id
                ? 'ring-1 ring-[var(--color-primary)]'
                : ''
            }`}
          >
            <span className="text-sm font-mono text-[var(--color-text-muted)] w-4 shrink-0">
              {task.position}
            </span>

            <button
              onClick={() =>
                toggleComplete.mutate({ id: task.id, done: task.done })
              }
              className={`w-5 h-5 rounded border shrink-0 flex items-center justify-center transition-colors ${
                task.done
                  ? 'border-[var(--color-primary)] bg-[var(--color-primary)]/20 text-[var(--color-primary)]'
                  : 'border-white/30 hover:border-white/50'
              }`}
            >
              {task.done && <span className="text-xs">✓</span>}
            </button>

            <div className="flex-1 min-w-0">
              <InlineEditableText
                value={task.title}
                editing={editingId === task.id}
                onStartEdit={() => startEdit(task)}
                onStopEdit={() => setEditingId(null)}
                onSave={title => updateTask.mutate({ id: task.id, title })}
                draftKey="daily-task:edit-title"
                displayClassName={
                  task.done
                    ? 'line-through text-[var(--color-text-muted)]'
                    : 'text-[var(--color-text)]'
                }
              />
              <div className="flex items-center gap-3">
                <HabitCue task={task} />
                <HabitGamingGate task={task} />
                <HabitGamingUnlock task={task} />
              </div>
            </div>

            <HabitWeek task={task} today={today} />

            <div className="flex items-center gap-1 shrink-0">
              <button
                onClick={() => moveTask(index, -1)}
                disabled={index === 0}
                className="p-1 rounded text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:bg-white/10 disabled:opacity-20 transition-colors text-xs"
                title="Move up"
              >
                ↑
              </button>
              <button
                onClick={() => moveTask(index, 1)}
                disabled={index === tasks.length - 1}
                className="p-1 rounded text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:bg-white/10 disabled:opacity-20 transition-colors text-xs"
                title="Move down"
              >
                ↓
              </button>
              {showDelete && (
                <button
                  onClick={() => deleteTask.mutate(task.id)}
                  className="p-1 rounded text-[var(--color-text-muted)] hover:text-red-400 hover:bg-white/10 transition-colors text-xs ml-1"
                  title="Delete"
                >
                  ✕
                </button>
              )}
            </div>
          </div>
        ))}

        {tasks.length === 0 && !showAdd && !isLoading && (
          <div className="text-center py-6 text-[var(--color-text-muted)] text-sm">
            No habits yet. Add up to {MAX_DAILY_TASKS}, ordered by importance.
            They reset at 4am.
          </div>
        )}
      </div>

      {showAdd && (
        <div className="mt-3 flex gap-2">
          <input
            autoFocus
            value={newTitle}
            onChange={e => setNewTitle(e.target.value)}
            onKeyDown={e => {
              if (e.key === 'Enter' && newTitle.trim())
                createTask.mutate(newTitle.trim());
              if (e.key === 'Escape') {
                setShowAdd(false);
                setNewTitle('');
              }
            }}
            placeholder="Habit…"
            className="flex-1 bg-[var(--color-surface)] border border-white/20 rounded px-3 py-2 text-sm text-[var(--color-text)] placeholder-[var(--color-text-muted)] outline-none focus:border-[var(--color-primary)]"
          />
          <button
            onClick={() => {
              if (newTitle.trim()) createTask.mutate(newTitle.trim());
            }}
            disabled={!newTitle.trim() || createTask.isPending}
            className="px-3 py-2 rounded bg-[var(--color-primary)]/20 text-[var(--color-primary)] hover:bg-[var(--color-primary)]/30 disabled:opacity-40 transition-colors text-sm"
          >
            Add
          </button>
          <button
            onClick={() => {
              setShowAdd(false);
              setNewTitle('');
            }}
            className="px-3 py-2 rounded text-[var(--color-text-muted)] hover:bg-white/10 transition-colors text-sm"
          >
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}

/** The last seven days as dots, and the running streak. */
/** The if-then half of a habit — "after coffee" — shown under its title and
 *  edited in place. Saved on blur; an empty cue clears it. */
function HabitCue({ task }: { task: DailyTask }) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState<string | null>(null);
  const save = useMutation({
    mutationFn: (cue: string) => api.tasks.setCue(task.id, cue),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['tasks'] }),
  });
  if (draft === null) {
    return (
      <button
        type="button"
        onClick={() => setDraft(task.cue ?? '')}
        className="block text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
      >
        {task.cue ? `↳ ${task.cue}` : '+ cue'}
      </button>
    );
  }
  return (
    <input
      autoFocus
      aria-label={`Cue for ${task.title}`}
      value={draft}
      placeholder="After my morning coffee"
      onChange={e => setDraft(e.target.value)}
      onBlur={() => {
        if (draft.trim() !== (task.cue ?? '')) save.mutate(draft.trim());
        setDraft(null);
      }}
      onKeyDown={e => {
        if (e.key === 'Enter') e.currentTarget.blur();
        if (e.key === 'Escape') setDraft(null);
      }}
      className="mt-0.5 w-full bg-transparent border-b border-white/20 text-xs outline-none"
    />
  );
}

/** Whether games stay locked until this habit is ticked (or excused) today
 *  (backend/gaming/lock.py). The override still goes round it. */
function HabitGamingGate({ task }: { task: DailyTask }) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (on: boolean) => api.tasks.setGamingRequired(task.id, on),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tasks'] });
      queryClient.invalidateQueries({ queryKey: ['gaming'] });
    },
  });
  const on = save.isPending ? !!save.variables : !!task.gamingRequired;
  return (
    <label
      className="flex items-center gap-1 text-xs text-[var(--color-text-muted)] cursor-pointer select-none"
      title="Games stay locked until this habit is ticked today"
    >
      <input
        type="checkbox"
        checked={on}
        disabled={save.isPending}
        onChange={e => save.mutate(e.target.checked)}
        aria-label={`Required before gaming: ${task.title}`}
      />
      Before gaming
    </label>
  );
}

/** Whether ticking this habit can buy game time. Off for one that can't be
 *  done on demand ("in bed by ten"), as the assistant judged it or as set
 *  here. */
function HabitGamingUnlock({ task }: { task: DailyTask }) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: (on: boolean) => api.tasks.setNoGaming(task.id, !on),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['tasks'] });
      queryClient.invalidateQueries({ queryKey: ['gaming'] });
    },
  });
  const on = save.isPending ? !!save.variables : !task.noGaming;
  return (
    <label
      className="flex items-center gap-1 text-xs text-[var(--color-text-muted)] cursor-pointer select-none"
      title="Off for things that can't be done whenever you like"
    >
      <input
        type="checkbox"
        checked={on}
        disabled={save.isPending}
        onChange={e => save.mutate(e.target.checked)}
        aria-label={`Can unlock gaming: ${task.title}`}
      />
      Unlocks gaming
    </label>
  );
}

function HabitWeek({ task, today }: { task: DailyTask; today: string }) {
  const streak = streakLabel(task.streak);
  const best = task.longestStreak ?? 0;
  return (
    <div
      className="flex items-center gap-2 shrink-0"
      title={best > 0 ? `Longest streak: ${best} days` : undefined}
    >
      <div className="flex gap-0.5" aria-label="Last seven days">
        {recentDays(task.history, today, 7, task.excused).map(
          ({ day, done, excused }) => (
            <span
              key={day}
              title={excused ? `${day} — excused` : day}
              data-testid={
                done
                  ? 'habit-day-done'
                  : excused
                    ? 'habit-day-excused'
                    : 'habit-day'
              }
              className={`w-1.5 h-1.5 rounded-full ${
                done
                  ? 'bg-[var(--color-primary)]'
                  : excused
                    ? 'border border-white/40'
                    : 'bg-white/15'
              }`}
            />
          )
        )}
      </div>
      {streak && (
        <span
          className={`text-xs tabular-nums w-9 text-right ${
            task.atRisk ? 'text-red-400' : 'text-[var(--color-text-muted)]'
          }`}
          title={
            task.atRisk
              ? 'Missed yesterday — today keeps the streak alive'
              : undefined
          }
        >
          {streak}
        </span>
      )}
    </div>
  );
}
