// The one writing goal (backend/writing/goal.py) and the clock behind its
// minutes: time counts while an editor is open, the window is visible and
// something was typed, clicked or scrolled recently.

export const IDLE_SECONDS = 120;

export function goalAmount(
  unit: 'words' | 'minutes',
  words: number,
  seconds: number
): number {
  return unit === 'words' ? Math.max(0, words) : Math.floor(seconds / 60);
}

export function isWriting(
  now: number,
  lastActivity: number,
  visible: boolean
): boolean {
  return visible && now - lastActivity <= IDLE_SECONDS * 1000;
}

/** Changes at 4am, when a new session has to begin. */
export function writingDay(now: number): string {
  return new Date(now - 4 * 3600 * 1000).toDateString();
}
