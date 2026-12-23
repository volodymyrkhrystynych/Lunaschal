import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api, type GamingChoice, type GamingStatus } from '../../hooks/api';
import { ExerciseHowTo } from '../ExerciseGuide';
import {
  WEEKDAY_LABELS,
  acceptableReason,
  exerciseLine,
  gamingSummary,
  skipsLine,
  toggleDay,
} from '@/lib/gamingLock';

/** The gaming lock (backend/gaming/): the server keeps game launchers closed
 *  until a session is open — on a workday by telling the chat you're done
 *  with work, on any other day by asking to play — and closes them again at
 *  the stop time or when the play budget runs out. An hour more is bought
 *  here or in the chat with a finished to-do. The override is here too,
 *  behind a typed reason, and it shows up as a missed item in the review. */
export function GamingLockSection() {
  const queryClient = useQueryClient();
  const { data: status } = useQuery({
    queryKey: ['gaming'],
    queryFn: api.gaming.status,
  });
  const [overriding, setOverriding] = useState(false);
  const [reason, setReason] = useState('');
  const [pauseInference, setPauseInference] = useState(true);
  const store = (data: GamingStatus) =>
    queryClient.setQueryData(['gaming'], data);
  const save = useMutation({
    mutationFn: (changes: Partial<GamingStatus['settings']>) =>
      api.gaming.updateSettings(changes),
    onSuccess: store,
  });
  const override = useMutation({
    mutationFn: () => api.gaming.override(reason, pauseInference),
    onSuccess: data => {
      store(data);
      setOverriding(false);
      setReason('');
    },
  });

  const extend = useMutation({
    mutationFn: (choice: GamingChoice) => api.gaming.extend(choice),
    onSuccess: store,
  });
  const skipHour = useMutation({
    mutationFn: () => api.gaming.skipForHour(),
    onSuccess: store,
  });

  if (!status) return <p className="text-sm">Loading…</p>;
  const { settings } = status;

  return (
    <div className="space-y-3 text-sm">
      <label className="flex items-center gap-2">
        <input
          type="checkbox"
          checked={settings.enabled}
          onChange={e => save.mutate({ enabled: e.target.checked })}
        />
        Gaming lock
      </label>
      {settings.enabled && (
        <div
          className="flex flex-wrap gap-1.5"
          role="group"
          aria-label="Workdays"
        >
          {WEEKDAY_LABELS.map((label, day) => {
            const on = settings.days.includes(day);
            return (
              <button
                key={label}
                type="button"
                aria-pressed={on}
                onClick={() =>
                  save.mutate({ days: toggleDay(settings.days, day) })
                }
                className={`px-2 py-0.5 rounded border text-xs ${
                  on
                    ? 'border-[var(--color-accent)] text-[var(--color-accent)]'
                    : 'border-white/10 text-[var(--color-text-muted)]'
                }`}
              >
                {label}
              </button>
            );
          })}
        </div>
      )}
      <p className="text-xs text-[var(--color-text-muted)]">
        The server closes Steam, Battle.net, Lutris and Heroic until a session
        is open. On workdays (above) you open one by telling the chat you're
        done with work and finishing a to-do; on other days by asking to play. A
        session is two hours of play, then an hour per finished to-do — up to
        five hours on a workday, ten on a day off — and ends at the stop time
        you pick. Habits marked “Before gaming” in the habit list have to be
        ticked first, every day.
      </p>
      {settings.enabled && (
        <label className="flex items-center gap-2 text-xs">
          <input
            type="checkbox"
            checked={settings.exercise !== false}
            onChange={e => save.mutate({ exercise: e.target.checked })}
          />
          Exercise before every unlock and extra hour (three home exercises with
          two 20 lb dumbbells at most, shown with how to do them, a little more
          over time)
        </label>
      )}
      <p data-testid="gaming-status">{gamingSummary(status)}</p>
      {status.exercise && (
        <div className="text-xs space-y-0.5" data-testid="gaming-exercise">
          <p className="text-[var(--color-text-muted)]">
            {status.exercise.step === 0
              ? 'Exercise to unlock — log these in your workouts:'
              : 'Exercise for the next hour — log these in your workouts:'}
          </p>
          {status.exercise.items.map(i => (
            <div key={i.name} className="space-y-1">
              <p>
                {i.met ? '☑' : '☐'} {exerciseLine(i)}
              </p>
              {i.guide && !i.met && <ExerciseHowTo guide={i.guide} />}
            </div>
          ))}
        </div>
      )}
      {!!status.requiredHabits?.length && (
        <p className="text-xs" data-testid="gaming-required">
          Habits to tick first:{' '}
          {status.requiredHabits.map(h => h.title).join(', ')}
        </p>
      )}
      {status.session?.canExtend && !!status.choices?.length && (
        <div className="space-y-1">
          <p className="text-xs text-[var(--color-text-muted)]">
            Finish one of these, then buy an hour:
          </p>
          {status.choices.map(choice => (
            <button
              key={choice.id}
              type="button"
              disabled={extend.isPending}
              onClick={() => extend.mutate(choice)}
              className="block text-left text-xs underline disabled:opacity-50"
            >
              Another hour for “{choice.title}”
            </button>
          ))}
          {extend.error && (
            <p className="text-xs text-red-400">{extend.error.message}</p>
          )}
        </div>
      )}
      {status.session?.canExtend && !!status.skips?.left && (
        <div className="space-y-1">
          <button
            type="button"
            disabled={skipHour.isPending}
            onClick={() => skipHour.mutate()}
            className="block text-left text-xs underline disabled:opacity-50"
          >
            Another hour with a skip point
          </button>
          {skipHour.error && (
            <p className="text-xs text-red-400">{skipHour.error.message}</p>
          )}
        </div>
      )}
      {status.skips && (
        <div className="text-xs space-y-0.5" data-testid="gaming-skips">
          <p>{skipsLine(status.skips)}</p>
          {status.skips.reason && (
            <p className="text-[var(--color-text-muted)]">
              Coach: {status.skips.reason}
            </p>
          )}
          <p className="text-[var(--color-text-muted)]">
            Earlier weeks:{' '}
            {status.skips.history
              .slice(1)
              .map(w => `${w.used}/${w.allowance}`)
              .join(', ')}
          </p>
          <p className="text-[var(--color-text-muted)]">
            A skip point, spent on a gaming card, buys that unlock or hour
            without its habits, to-do or exercise. Your coach sets how many you
            get each week from how you use them — ask in the chat.
          </p>
        </div>
      )}
      {status.locked &&
        !status.session &&
        (overriding ? (
          <div className="space-y-2">
            <textarea
              aria-label="Why unlock without the review"
              placeholder="Why now, without closing out work?"
              value={reason}
              onChange={e => setReason(e.target.value)}
              className="w-full bg-[var(--color-bg)] border border-white/10 rounded px-2 py-1"
              rows={2}
            />
            <label className="flex items-center gap-2 text-xs">
              <input
                type="checkbox"
                checked={pauseInference}
                onChange={e => setPauseInference(e.target.checked)}
              />
              Also pause GPU inference
            </label>
            <p className="text-xs text-[var(--color-text-muted)]">
              This counts as a missed item in today's review, with your reason.
            </p>
            <div className="flex gap-2">
              <button
                type="button"
                disabled={!acceptableReason(reason) || override.isPending}
                onClick={() => override.mutate()}
                className="px-2 py-1 rounded border border-red-500/50 text-red-400 disabled:opacity-50"
              >
                Unlock anyway
              </button>
              <button type="button" onClick={() => setOverriding(false)}>
                Cancel
              </button>
            </div>
            {override.error && (
              <p className="text-xs text-red-400">{override.error.message}</p>
            )}
          </div>
        ) : (
          <button
            type="button"
            onClick={() => setOverriding(true)}
            className="text-xs text-red-400 underline"
          >
            Unlock without the review…
          </button>
        ))}
    </div>
  );
}
