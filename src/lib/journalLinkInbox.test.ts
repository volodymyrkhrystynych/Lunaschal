import { expect, it, vi } from 'vitest';
import {
  queueJournalLink,
  subscribeQueuedJournalLinks,
  takeQueuedJournalLinks,
} from './journalLinkInbox';

it('hands each queued link over once, without duplicates', () => {
  queueJournalLink('https://youtu.be/a');
  queueJournalLink('https://youtu.be/a');
  queueJournalLink('https://youtu.be/b');
  expect(takeQueuedJournalLinks()).toEqual([
    'https://youtu.be/a',
    'https://youtu.be/b',
  ]);
  expect(takeQueuedJournalLinks()).toEqual([]);
});

it('tells an open composer, until it unsubscribes', () => {
  const listener = vi.fn();
  const off = subscribeQueuedJournalLinks(listener);
  queueJournalLink('https://youtu.be/c');
  expect(listener).toHaveBeenCalledTimes(1);
  off();
  queueJournalLink('https://youtu.be/d');
  expect(listener).toHaveBeenCalledTimes(1);
  takeQueuedJournalLinks();
});
