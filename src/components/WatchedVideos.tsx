import { useMemo, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../hooks/api';
import {
  dayLabel,
  formatDuration,
  groupByDay,
  syncLine,
  type WatchedVideo,
} from '../lib/youtubeHistory';

const KEY = ['youtube-history'] as const;

/**
 * The YouTube watch history, read off youtube.com/feed/history by the browser
 * extension's control tab. "Journal about this" stages the video in the
 * composer; saving the entry is what downloads it (the ordinary journal link
 * import), and marks the video as written about here.
 */
export function WatchedVideos({
  onJournal,
}: {
  onJournal: (video: WatchedVideo) => void;
}) {
  const queryClient = useQueryClient();
  const [hideJournaled, setHideJournaled] = useState(true);
  const { data, isLoading, error } = useQuery({
    queryKey: [...KEY, hideJournaled],
    queryFn: () => api.youtubeHistory.list({ limit: 200, hideJournaled }),
    // The extension syncs every ten minutes; a list left open should notice.
    refetchInterval: 60_000,
  });
  const dismiss = useMutation({
    mutationFn: (id: string) => api.youtubeHistory.dismiss(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });
  const purge = useMutation({
    mutationFn: () => api.youtubeHistory.purge(),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: KEY }),
  });
  const clearAll = () => {
    if (
      window.confirm(
        'Clear the stored watch history? Videos you have written about and ones you hid are kept. The rest are deleted from Lunaschal but stay in your YouTube history, so the next sync brings them back as new, unwritten-about entries.'
      )
    )
      purge.mutate();
  };
  const groups = useMemo(() => groupByDay(data?.items ?? []), [data]);

  return (
    <div
      className="mb-4 p-4 bg-[var(--color-surface)] rounded-lg border border-white/10"
      aria-label="Watched videos"
    >
      <div className="flex items-center gap-3 mb-3">
        <h2 className="font-medium">Watched on YouTube</h2>
        <span className="text-xs text-[var(--color-text-muted)]">
          {data ? syncLine(data.lastSyncAt) : ''}
        </span>
        <label className="ml-auto text-sm text-[var(--color-text-muted)] flex items-center gap-1">
          <input
            type="checkbox"
            checked={hideJournaled}
            onChange={e => setHideJournaled(e.target.checked)}
          />
          Hide ones I’ve written about
        </label>
        <button
          onClick={clearAll}
          className="px-2 py-1 text-xs border border-white/20 rounded text-[var(--color-text-muted)] hover:bg-white/10"
        >
          Clear history
        </button>
      </div>

      {isLoading && (
        <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
      )}
      {error && (
        <p className="text-sm text-red-400" role="alert">
          {(error as Error).message}
        </p>
      )}
      {data && data.total === 0 && (
        <p className="text-sm text-[var(--color-text-muted)]">
          Nothing yet. Open the extension’s “YouTube watch history” tab in the
          browser you watch in and leave it running — it reads
          youtube.com/feed/history and sends it here.
        </p>
      )}
      {data && data.total > 0 && data.items.length === 0 && (
        <p className="text-sm text-[var(--color-text-muted)]">
          Everything here has been written about.
        </p>
      )}

      <div className="max-h-96 overflow-y-auto space-y-3">
        {groups.map(group => (
          <section key={group.day}>
            <h3 className="text-xs uppercase tracking-wide text-[var(--color-text-muted)] mb-1">
              {dayLabel(group.day)}
            </h3>
            <ul className="space-y-2">
              {group.items.map(video => (
                <li key={video.id} className="flex gap-3 items-start">
                  <div className="relative shrink-0 w-32 aspect-video rounded bg-black/30">
                    {video.durationSeconds != null && (
                      <span className="absolute bottom-1 right-1 text-[10px] px-1 rounded bg-black/70 text-white">
                        {formatDuration(video.durationSeconds)}
                      </span>
                    )}
                    {video.progress != null && video.progress > 0 && (
                      <span
                        className="absolute bottom-0 left-0 h-0.5 bg-red-500"
                        style={{ width: `${video.progress}%` }}
                      />
                    )}
                  </div>
                  <div className="min-w-0 flex-1">
                    <a
                      href={video.url}
                      target="_blank"
                      rel="noreferrer"
                      className="text-sm font-medium hover:underline line-clamp-2"
                    >
                      {video.title}
                    </a>
                    <div className="text-xs text-[var(--color-text-muted)]">
                      {video.channel}
                      {video.journaled && (
                        <span className="ml-2 text-[var(--color-primary)]">
                          ✓ in your journal
                        </span>
                      )}
                    </div>
                    <div className="mt-1 flex gap-2">
                      <button
                        onClick={() => onJournal(video)}
                        className="px-2 py-1 text-xs bg-[var(--color-primary)] text-white rounded hover:bg-[var(--color-primary)]/80"
                      >
                        Journal about this
                      </button>
                      <button
                        onClick={() => dismiss.mutate(video.id)}
                        title="Remove from this list (it stays in your YouTube history)"
                        className="px-2 py-1 text-xs border border-white/20 rounded text-[var(--color-text-muted)] hover:bg-white/10"
                      >
                        Hide
                      </button>
                    </div>
                  </div>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>
    </div>
  );
}
