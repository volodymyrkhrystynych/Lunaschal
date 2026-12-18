/**
 * Links waiting to be staged in the Journal composer.
 *
 * The watch-history list lives outside the composer, which holds its staged
 * links in its own state; this is the hand-off. A link queued here is picked up
 * by the composer when it mounts, or at once if it is already open, and each
 * link is delivered once.
 */
const queued: string[] = [];
const listeners = new Set<() => void>();

export function queueJournalLink(url: string): void {
  if (!queued.includes(url)) queued.push(url);
  listeners.forEach(listener => listener());
}

/** Everything queued, removed from the queue. */
export function takeQueuedJournalLinks(): string[] {
  return queued.splice(0, queued.length);
}

export function subscribeQueuedJournalLinks(listener: () => void): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}
