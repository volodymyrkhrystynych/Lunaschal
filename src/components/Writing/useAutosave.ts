import { useCallback, useEffect, useRef } from 'react';

const SAVE_DEBOUNCE_MS = 1500;

/** Saves after typing stops, and at once if the editor is closing: leaving a
 * chapter inside the pause used to drop what had just been typed. */
export function useAutosave(save: (text: string) => void) {
  const latest = useRef(save);
  latest.current = save;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pending = useRef<string | null>(null);

  const cancel = useCallback(() => {
    if (timer.current) clearTimeout(timer.current);
    pending.current = null;
  }, []);

  const flush = useCallback(() => {
    const text = pending.current;
    cancel();
    if (text !== null) latest.current(text);
  }, [cancel]);

  const schedule = useCallback(
    (text: string) => {
      cancel();
      pending.current = text;
      timer.current = setTimeout(flush, SAVE_DEBOUNCE_MS);
    },
    [cancel, flush]
  );

  useEffect(() => {
    window.addEventListener('pagehide', flush);
    return () => {
      window.removeEventListener('pagehide', flush);
      flush();
    };
  }, [flush]);

  return { schedule, cancel };
}
