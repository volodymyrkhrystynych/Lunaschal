import { useDraftState } from '@/hooks/useDraftState';
import { TodoItem, TodoPayload } from '../../hooks/api';
import {
  ESTIMATE_STEPS,
  estimateLabel,
  formatCompletedAt,
  formatDue,
  priorityFlag,
  repeatLabel,
} from '../../lib/todos';
import { InlineEditableText } from '../InlineEditableText';
import { AuthoredText } from '../AuthoredText';
import { ListRowShell } from '../ListRow';

interface TodoRowProps {
  todo: TodoItem;
  selected: boolean;
  ringed: boolean;
  /** Delete is behind a toggle in the section header, the way the workout log
   *  and the journal hide theirs — an ✕ on every row, one tap from destroying
   *  an item, sat directly beside the row's own click targets. */
  showDelete: boolean;
  onSelect: () => void;
  onUpdate: (data: TodoPayload) => void;
  onDelete: () => void;
}

export function TodoRow({
  todo,
  selected,
  ringed,
  showDelete,
  onSelect,
  onUpdate,
  onDelete,
}: TodoRowProps) {
  const [editing, setEditing] = useDraftState(`todo:${todo.id}:editing`, false);

  const saveEdit = (title: string) => {
    if (title !== todo.title) onUpdate({ title });
    setEditing(false);
  };

  const due = formatDue(todo.due);
  const repeat = repeatLabel(todo.repeatInterval, todo.repeatUnit);
  const flag = priorityFlag(todo.priority);

  return (
    <ListRowShell
      id={`todo-row-${todo.id}`}
      onClick={onSelect}
      align="start"
      className={`p-3 rounded-lg border transition-colors ${
        todo.done
          ? 'border-white/5 bg-white/3 opacity-60'
          : 'border-white/10 bg-[var(--color-surface)]'
      } ${ringed ? 'ring-1 ring-[var(--color-primary)]' : ''}`}
      leading={
        <button
          onClick={e => {
            e.stopPropagation();
            onUpdate({ done: !todo.done });
          }}
          className={`w-5 h-5 rounded border shrink-0 flex items-center justify-center transition-colors ${
            todo.done
              ? 'border-[var(--color-primary)] bg-[var(--color-primary)]/20 text-[var(--color-primary)]'
              : 'border-white/30 hover:border-white/50'
          }`}
        >
          {todo.done && <span className="text-xs">✓</span>}
        </button>
      }
      title={
        <InlineEditableText
          value={todo.title}
          editing={editing}
          onStartEdit={() => setEditing(true)}
          onStopEdit={() => setEditing(false)}
          onSave={saveEdit}
          draftKey={`todo:${todo.id}:edit-title`}
          stopClickPropagation
          displayClassName={
            todo.done
              ? 'line-through text-[var(--color-text-muted)]'
              : 'text-[var(--color-text)]'
          }
          display={
            todo.done ? undefined : (
              <AuthoredText
                text={todo.title}
                authorship={todo.authorship}
                field="title"
                fallback="u"
              />
            )
          }
        />
      }
      subtitle={
        <>
          {todo.notes && (
            <div
              className={`text-xs text-[var(--color-text-muted)] mt-0.5 ${
                selected ? 'whitespace-pre-wrap' : 'truncate'
              }`}
            >
              {todo.notes}
            </div>
          )}
          {selected && !todo.done && (
            <EstimateEditor todo={todo} onUpdate={onUpdate} />
          )}
        </>
      }
      trailing={
        <>
          {flag && !todo.done && (
            <span
              className={`text-xs font-medium ${flag.className}`}
              title={flag.title}
            >
              ⚑{flag.label}
            </span>
          )}
          {due && (
            <span
              className={`text-xs ${
                due.overdue && !todo.done
                  ? 'text-red-400'
                  : 'text-[var(--color-text-muted)]'
              }`}
            >
              {due.label}
            </span>
          )}
          {repeat && (
            <span className="text-xs text-[var(--color-text-muted)]">
              ↻ {repeat}
            </span>
          )}
          {!todo.done && todo.estMinutes != null && (
            <span className="text-xs text-[var(--color-text-muted)]">
              {estimateLabel(todo.estMinutes)}
            </span>
          )}
          {!todo.done && todo.important === 0 && (
            <span className="text-xs text-[var(--color-text-muted)]">
              not important
            </span>
          )}
          {todo.done && todo.completedAt && (
            <span className="text-xs text-[var(--color-text-muted)]">
              {formatCompletedAt(todo.completedAt)}
            </span>
          )}
          {showDelete && (
            <button
              onClick={e => {
                e.stopPropagation();
                onDelete();
              }}
              className="p-1 rounded text-[var(--color-text-muted)] hover:text-red-400 hover:bg-white/10 transition-colors text-xs"
              title="Delete"
            >
              ✕
            </button>
          )}
        </>
      }
    />
  );
}

/** How long it takes and whether it matters, set by hand on a selected row.
 *  The assistant sizes every to-do up (backend/ai/todo_assessment.py); a
 *  value set here is the user's and is never replaced. Only important
 *  to-dos are offered for game time, quickest first. */
function EstimateEditor({
  todo,
  onUpdate,
}: {
  todo: TodoItem;
  onUpdate: (data: TodoPayload) => void;
}) {
  const stop = (e: { stopPropagation: () => void }) => e.stopPropagation();
  return (
    <div
      className="flex flex-wrap items-center gap-3 mt-1.5 text-xs text-[var(--color-text-muted)]"
      onClick={stop}
    >
      <label className="flex items-center gap-1">
        Takes about
        <select
          aria-label="Takes about"
          value={todo.estMinutes ?? ''}
          onChange={e =>
            onUpdate({
              estMinutes: e.target.value ? Number(e.target.value) : null,
            })
          }
          className="bg-[var(--color-bg)] border border-white/10 rounded px-1"
        >
          <option value="">not sized</option>
          {ESTIMATE_STEPS.map(m => (
            <option key={m} value={m}>
              {estimateLabel(m).slice(1)}
            </option>
          ))}
        </select>
      </label>
      <label className="flex items-center gap-1">
        <input
          type="checkbox"
          checked={todo.important !== 0}
          onChange={e => onUpdate({ important: e.target.checked })}
        />
        Important
      </label>
      <label
        className="flex items-center gap-1"
        title="Off for things that can't be done whenever you like"
      >
        <input
          type="checkbox"
          checked={!todo.noGaming}
          onChange={e => onUpdate({ noGaming: !e.target.checked })}
        />
        Can unlock gaming
      </label>
      {todo.assessmentSource === 'user' ? (
        <button
          type="button"
          className="underline"
          onClick={() => onUpdate({ reassess: true })}
        >
          Let the assistant estimate
        </button>
      ) : (
        todo.assessmentSource === 'ai' && <span>sized by the assistant</span>
      )}
    </div>
  );
}
