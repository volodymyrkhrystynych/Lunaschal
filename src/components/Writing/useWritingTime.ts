import { useEffect } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '../../hooks/api';
import { isWriting, writingDay } from '../../lib/writingGoal';
import { ulid } from '../../lib/ulid';

const REPORT_EVERY = 30;
const ACTIVITY = ['keydown', 'pointerdown', 'wheel', 'paste'] as const;

/** Counts the time spent writing while an editor is mounted. Each report
 * carries the session's running total, so a lost one is made up by the next. */
export function useWritingTime() {
  const client = useQueryClient();

  useEffect(() => {
    let id = ulid();
    let startedAt = Date.now();
    let seconds = 0;
    let sent = 0;
    let lastActivity = Date.now();

    const report = () => {
      if (seconds === sent) return;
      const total = seconds;
      api.writing
        .reportSession(id, total, Math.floor(startedAt / 1000))
        ?.then(() => {
          sent = Math.max(sent, total);
          void client.invalidateQueries({ queryKey: ['writing', 'goal'] });
        })
        .catch(() => {});
    };
    const active = () => {
      lastActivity = Date.now();
    };
    const tick = () => {
      const now = Date.now();
      if (!isWriting(now, lastActivity, !document.hidden)) return;
      if (writingDay(now) !== writingDay(startedAt)) {
        report();
        id = ulid();
        startedAt = now;
        seconds = sent = 0;
      }
      seconds += 1;
      if (seconds % REPORT_EVERY === 0) report();
    };
    const hidden = () => {
      if (document.hidden) report();
      else active();
    };

    ACTIVITY.forEach(name => window.addEventListener(name, active, true));
    document.addEventListener('visibilitychange', hidden);
    const timer = setInterval(tick, 1000);
    return () => {
      clearInterval(timer);
      ACTIVITY.forEach(name => window.removeEventListener(name, active, true));
      document.removeEventListener('visibilitychange', hidden);
      report();
    };
  }, [client]);
}
