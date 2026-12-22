// @vitest-environment jsdom
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, expect, it, vi } from 'vitest';
import { WatchedVideos } from './WatchedVideos';
import { api } from '../hooks/api';
import type { WatchedHistory, WatchedVideo } from '../lib/youtubeHistory';

vi.mock('../hooks/api', () => ({
  api: {
    youtubeHistory: {
      list: vi.fn(),
      dismiss: vi.fn(),
      restore: vi.fn(),
      purge: vi.fn(),
    },
  },
}));

const video = (over: Partial<WatchedVideo> = {}): WatchedVideo => ({
  id: 'h1',
  videoId: 'aircAruvnKk',
  url: 'https://www.youtube.com/watch?v=aircAruvnKk',
  thumbnailUrl: 'https://i.ytimg.com/vi/aircAruvnKk/mqdefault.jpg',
  title: 'But what is a neural network?',
  channel: '3Blue1Brown',
  durationSeconds: 1100,
  progress: 40,
  watchedDay: '2020-01-02',
  journaled: false,
  journalEntryId: null,
  ...over,
});

const history = (
  items: WatchedVideo[],
  total = items.length
): WatchedHistory => ({
  items,
  hasMore: false,
  total,
  lastSyncAt: 1_700_000_000,
});

function mount(onJournal = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <WatchedVideos onJournal={onJournal} />
    </QueryClientProvider>
  );
  return onJournal;
}

beforeEach(() => vi.clearAllMocks());

it('lists videos and hands the chosen one to the composer', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([video()]));
  const onJournal = mount();
  expect(await screen.findByText('But what is a neural network?')).toBeTruthy();
  expect(screen.getByText('18:20')).toBeTruthy();
  fireEvent.click(screen.getByText('Journal about this'));
  expect(onJournal).toHaveBeenCalledWith(
    expect.objectContaining({ videoId: 'aircAruvnKk' })
  );
});

it('hides what has been written about unless asked, and asks again on toggle', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([video()]));
  mount();
  await screen.findByText('But what is a neural network?');
  expect(api.youtubeHistory.list).toHaveBeenLastCalledWith(
    expect.objectContaining({ hideJournaled: true })
  );
  fireEvent.click(screen.getByRole('checkbox'));
  await waitFor(() =>
    expect(api.youtubeHistory.list).toHaveBeenLastCalledWith(
      expect.objectContaining({ hideJournaled: false })
    )
  );
});

it('marks a journaled video', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(
    history([video({ journaled: true, journalEntryId: 'e1' })])
  );
  mount();
  expect(await screen.findByText(/in your journal/)).toBeTruthy();
});

it('explains an empty history, and an all-journaled one differently', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([], 0));
  mount();
  expect(await screen.findByText(/Nothing yet/)).toBeTruthy();
});

it('says everything has been written about when only journaled ones remain', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([], 5));
  mount();
  expect(
    await screen.findByText(/Everything here has been written about/)
  ).toBeTruthy();
});

it('hides a video from the list', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([video()]));
  vi.mocked(api.youtubeHistory.dismiss).mockResolvedValue({ ok: true });
  mount();
  await screen.findByText('But what is a neural network?');
  fireEvent.click(screen.getByText('Hide'));
  await waitFor(() =>
    expect(api.youtubeHistory.dismiss).toHaveBeenCalledWith('h1')
  );
});

it('loads no thumbnails from Google', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([video()]));
  mount();
  await screen.findByText('But what is a neural network?');
  expect(document.querySelector('img')).toBeNull();
});

it('clears the stored history only after a confirm', async () => {
  vi.mocked(api.youtubeHistory.list).mockResolvedValue(history([video()]));
  vi.mocked(api.youtubeHistory.purge).mockResolvedValue({ removed: 1 });
  mount();
  await screen.findByText('But what is a neural network?');
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  fireEvent.click(screen.getByText('Clear history'));
  expect(api.youtubeHistory.purge).not.toHaveBeenCalled();
  confirm.mockReturnValue(true);
  fireEvent.click(screen.getByText('Clear history'));
  await waitFor(() => expect(api.youtubeHistory.purge).toHaveBeenCalled());
  confirm.mockRestore();
});
