import { lazy, memo, Suspense, useEffect, useState } from 'react';
import { UndoRotation } from './UndoRotation';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { type JournalAttachment, api } from '../hooks/api';
import { useAttachmentUpload } from '../hooks/useAttachmentUpload';
import { ImageLightbox, useLightbox } from './ImageLightbox';
import { mapLink } from '../lib/food';
// The same formatter the Study desk labels its videos with — one shape for
// a runtime across the app.
import { formatDuration } from '../lib/study';
import { AttachmentButtons } from './AttachmentButtons';
import { CollapsibleText } from './CollapsibleText';
import {
  canDescribeAudio,
  canTranscribe,
  describeAudioLabel,
  filesFromTransfer,
  formatBytes,
  hasRunningTranscription,
  rejectedFilesMessage,
  summarizeAttachments,
  transcribeLabel,
} from '../lib/journalAttachments';

// pdf.js is a large chunk and most entries carry no page; load it on first open.
const PdfViewer = lazy(() =>
  import('./Study/PdfViewer').then(m => ({ default: m.PdfViewer }))
);

/**
 * Audio, video and photo attachments on a journal entry.
 *
 * Shown expanded, inline with the entry, rather than folded behind a click —
 * a voice memo or photo is part of what was recorded that day. The transcript
 * (speech-to-text) stays opt-in, produced only when asked for, because on this
 * hardware it costs a real CPU transcription; the non-speech audio/video
 * description auto-fires on upload instead (backend/routes/journal.py), since
 * it already runs as a background job and costs nothing to start eagerly.
 *
 * `editable` is what the Journal view's edit mode toggles: adding, renaming and
 * deleting need it, while playing a recording or reading a transcript does not.
 *
 * `children` (the entry's title/body fields) are rendered above the attachment
 * list and inside the same paste/drop target, so a voice memo copied on a phone
 * can be pasted straight into the editor rather than saved to Files first and
 * picked back out.
 */
/**
 * memo'd: this is mounted once per entry in the feed (twice over — the edit and
 * read branches), and re-rendering it re-runs summarizeAttachments and rebuilds
 * every <audio>/<video>/<img> element in the entry. Its props are stable data
 * from the query cache, so it re-renders when they actually change.
 */
export const JournalAttachments = memo(function JournalAttachments({
  entryId,
  attachments,
  editable,
  children,
}: {
  entryId: string;
  attachments: JournalAttachment[] | undefined;
  editable: boolean;
  children?: React.ReactNode;
}) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [imageRevisions, setImageRevisions] = useState<Record<string, number>>(
    {}
  );
  const list = attachments ?? [];

  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['journal'] });

  const {
    uploadFiles,
    isUploading,
    error: uploadError,
  } = useAttachmentUpload(entryId);

  const renameAttachment = useMutation({
    mutationFn: ({ id, name }: { id: string; name: string }) =>
      api.journal.attachments.rename(id, name),
    onSuccess: invalidate,
    onError: (e: Error) => setError(e.message),
  });

  const deleteAttachment = useMutation({
    mutationFn: (id: string) => api.journal.attachments.delete(id),
    onSuccess: invalidate,
    onError: (e: Error) => setError(e.message),
  });

  const rotateAttachment = useMutation({
    mutationFn: (id: string) => api.journal.attachments.rotate(id),
    onSuccess: (_, id) => {
      setError(null);
      // The file URL is deliberately stable. Bust the browser's image cache
      // immediately while the journal query catches up with the new size.
      setImageRevisions(current => ({
        ...current,
        [id]: (current[id] ?? 0) + 1,
      }));
      invalidate();
    },
    onError: (e: Error) => setError(e.message),
  });

  const linkAttachment = useMutation({
    mutationFn: (url: string) => api.journal.attachments.link(entryId, url),
    onSuccess: () => {
      setError(null);
      invalidate();
    },
    onError: (e: Error) => setError(e.message),
  });

  const transcribeAttachment = useMutation({
    mutationFn: (id: string) => api.journal.attachments.transcribe(id),
    onSuccess: () => {
      setError(null);
      invalidate();
    },
    onError: (e: Error) => setError(e.message),
  });

  const describeAudioAttachment = useMutation({
    mutationFn: (id: string) => api.journal.attachments.describeAudio(id),
    onSuccess: () => {
      setError(null);
      invalidate();
    },
    onError: (e: Error) => setError(e.message),
  });

  // The /events SSE stream already pushes a refetch when the background job
  // finishes, but it's a single long-lived connection that a sleeping Pocket 2
  // can drop silently. A slow poll while work is in flight is the belt to that
  // braces, and it stops the moment nothing is running.
  const running = hasRunningTranscription(list);
  useEffect(() => {
    if (!running) return;
    const t = setInterval(invalidate, 4000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, entryId]);

  // Paste and drop are the whole point of this being a wrapper: on a phone or an
  // iPad, a voice memo or clip is copied from its own app, and making the user
  // export it to Files and pick it back out is the step worth deleting.
  const onPaste = (e: React.ClipboardEvent) => {
    if (!editable) return;
    const { accepted, rejected } = filesFromTransfer(e.clipboardData);
    if (!accepted.length) {
      // A paste that carried files we can't take says so; one carrying no files
      // at all is ordinary text and must still reach the textarea underneath.
      setError(rejectedFilesMessage(rejected));
      return;
    }
    e.preventDefault();
    setError(null);
    uploadFiles(accepted);
  };

  const onDrop = (e: React.DragEvent) => {
    if (!editable) return;
    const { accepted, rejected } = filesFromTransfer(e.dataTransfer);
    setIsDragging(false);
    if (!accepted.length) {
      setError(rejectedFilesMessage(rejected));
      return;
    }
    e.preventDefault();
    setError(null);
    uploadFiles(accepted);
  };

  // Safari gives no paste affordance unless the tap lands in an editable field,
  // and the keyboard route is awkward on a tablet — so an explicit button that
  // reads the clipboard on a user gesture. Best-effort: whether Safari exposes a
  // copied .m4a here at all is up to Safari, hence the plain-spoken failure.
  const pasteFromClipboard = async () => {
    setError(null);
    try {
      const items = await navigator.clipboard.read();
      const files: File[] = [];
      for (const item of items) {
        const type = item.types.find(
          t =>
            t.startsWith('audio/') ||
            t.startsWith('video/') ||
            t.startsWith('image/')
        );
        if (!type) continue;
        const blob = await item.getType(type);
        files.push(new File([blob], '', { type }));
      }
      if (!files.length) {
        setError('The clipboard has no audio, video or image in it.');
        return;
      }
      uploadFiles(files);
    } catch (e) {
      setError(
        `Couldn't read the clipboard: ${(e as Error).message || 'not permitted'}`
      );
    }
  };

  const onDragOver = (e: React.DragEvent) => {
    if (!editable || !e.dataTransfer?.types?.includes('Files')) return;
    // Without this the browser navigates away to the dropped file.
    e.preventDefault();
    setIsDragging(true);
  };

  const shown = error ?? uploadError;
  // Images and audio/video are laid out differently: a photo is small and
  // several fit side by side, while a recording's controls (rename,
  // transcribe, transcript text) need the full width to stay readable. Rather
  // than one full-width card per attachment regardless of kind — which used
  // to leave a small thumbnail with most of the row empty beside it — images
  // get their own wrapping strip and everything else keeps the vertical list.
  const images = list.filter(a => a.kind === 'image');
  const others = list.filter(a => a.kind !== 'image');
  const attachmentRow = (a: JournalAttachment) => (
    <AttachmentRow
      key={a.id}
      attachment={a}
      editable={editable}
      onRename={name => renameAttachment.mutate({ id: a.id, name })}
      onDelete={() => deleteAttachment.mutate(a.id)}
      onRotate={() => rotateAttachment.mutate(a.id)}
      isRotating={rotateAttachment.isPending}
      imageRevision={imageRevisions[a.id] ?? 0}
      onTranscribe={() => transcribeAttachment.mutate(a.id)}
      onDescribeAudio={() => describeAudioAttachment.mutate(a.id)}
    />
  );
  const body =
    list.length === 0 && !editable ? null : (
      <div className="mt-3">
        <UndoRotation collection="journal" media={list} />
        {list.length > 0 && (
          <div className="text-xs text-[var(--color-text-muted)] mb-2">
            Attachments — {summarizeAttachments(list)}
          </div>
        )}

        <div className="space-y-2">
          {shown && (
            <div className="px-3 py-2 bg-red-500/10 border border-red-500/20 rounded text-sm text-red-400">
              {shown}
            </div>
          )}

          {images.length > 0 && (
            <div className="flex flex-wrap gap-2">
              {images.map(a => (
                <div key={a.id} className="w-56 shrink-0">
                  {attachmentRow(a)}
                </div>
              ))}
            </div>
          )}

          {others.map(attachmentRow)}

          {editable && (
            <AttachmentButtons
              idPrefix="journal"
              disabled={isUploading}
              onFiles={uploadFiles}
              onLink={url => linkAttachment.mutate(url)}
              extra={
                <>
                  <button
                    type="button"
                    onClick={pasteFromClipboard}
                    disabled={isUploading}
                    className="px-2 py-1 text-xs rounded border border-white/10 text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:border-white/20 disabled:opacity-50"
                  >
                    Paste
                  </button>
                  {isUploading ? (
                    <span className="text-xs text-[var(--color-text-muted)]">
                      Uploading…
                    </span>
                  ) : (
                    <span className="text-xs text-[var(--color-text-muted)]">
                      …or drop a file anywhere in this entry
                    </span>
                  )}
                </>
              }
            />
          )}
        </div>
      </div>
    );

  // Nothing to show and nothing to paste into: render the fields alone rather
  // than an empty wrapper.
  if (body === null) return <>{children}</>;

  // Otherwise the wrapper is the paste/drop target.
  return (
    <div
      onPaste={onPaste}
      onDrop={onDrop}
      onDragOver={onDragOver}
      onDragLeave={() => setIsDragging(false)}
      className={
        isDragging
          ? 'rounded outline-2 outline-dashed outline-[var(--color-primary)]'
          : undefined
      }
      data-testid="journal-attachment-dropzone"
    >
      {children}
      {body}
    </div>
  );
});

/**
 * A YouTube video watched and commented on.
 *
 * The poster rather than an autoplaying player: an entry can carry one of these
 * alongside photos and clips, and three videos all preloading is not a page the
 * Pocket 2 can open. Clicking swaps in the real `<video>`, pointed at the
 * archived 720p copy rather than at YouTube — the local file is the point of
 * downloading it, and it plays with the network off.
 *
 * The thumbnail is served from the SSD even though the video is on the archive
 * drive, so this still draws when the drive is unplugged; the player below it
 * is then the part that 404s.
 */
function RetryButton({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const retry = useMutation({
    mutationFn: () => api.journal.attachments.retry(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['journal'] }),
  });
  return (
    <button
      type="button"
      onClick={() => retry.mutate()}
      disabled={retry.isPending}
      className="ml-2 px-2 py-0.5 text-xs rounded border border-white/10 text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:border-white/20 disabled:opacity-50"
    >
      {retry.isPending ? 'Retrying…' : 'Retry'}
    </button>
  );
}

function hostOf(url: string | null | undefined): string {
  if (!url) return '';
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

/**
 * A web page shared into the entry, printed to PDF by the user's own browser
 * (the extension's archive tab — backend/journal/web_archive.py).
 *
 * It waits in `queued` for as long as no browser comes by, which is why the
 * card says whether one is connected: "waiting" and "nobody is coming" are
 * different problems. A page that was a login wall even in that browser keeps
 * the link and nothing else, and Retry is the fix once the user has signed in.
 */
function WebPageCard({ a }: { a: JournalAttachment }) {
  const [reading, setReading] = useState(false);
  const queryClient = useQueryClient();
  const queued = a.importStatus === 'queued';
  const host = hostOf(a.sourceUrl);

  const { data: progress } = useQuery({
    queryKey: ['journal', 'import', a.id],
    queryFn: () => api.journal.attachments.importStatus(a.id),
    enabled: queued,
    refetchInterval: 5000,
  });
  // The /events stream normally carries the result; this covers a tab whose
  // stream dropped while the page was printing.
  useEffect(() => {
    if (queued && progress?.done)
      queryClient.invalidateQueries({ queryKey: ['journal'] });
  }, [queued, progress?.done, queryClient]);

  const original = a.sourceUrl && (
    <a
      href={a.sourceUrl}
      target="_blank"
      rel="noreferrer"
      className="inline-block text-xs text-[var(--color-text-muted)] underline hover:text-[var(--color-text)] break-all"
    >
      {host || a.sourceUrl}
    </a>
  );

  if (queued) {
    return (
      <div className="rounded bg-black/30 px-3 py-3 text-xs text-[var(--color-text-muted)] space-y-1">
        <div className="flex items-center gap-2">
          <span className="animate-pulse" aria-hidden="true">
            ⏳
          </span>
          <span>
            {progress && progress.archiverOnline === false
              ? "Archiver offline — open the extension's journal link archive tab."
              : 'Waiting for the browser to archive this page…'}
          </span>
        </div>
        {original}
      </div>
    );
  }

  if (a.importStatus === 'login_required' || a.importStatus === 'error') {
    const login = a.importStatus === 'login_required';
    return (
      <div className="rounded bg-black/30 px-3 py-2 text-xs space-y-1">
        <div className="flex items-center flex-wrap gap-1">
          <span
            className={
              login
                ? 'rounded px-1.5 py-0.5 bg-amber-500/15 text-amber-300'
                : 'text-[var(--color-error,#f87171)]'
            }
          >
            {login
              ? 'Needs login — not archived'
              : 'Could not archive this page.'}
          </span>
          <RetryButton id={a.id} />
        </div>
        {!login && a.importError && (
          <div className="text-[var(--color-text-muted)]">{a.importError}</div>
        )}
        {original}
      </div>
    );
  }

  return (
    <div className="space-y-1">
      <button
        type="button"
        onClick={() => setReading(true)}
        disabled={!a.url}
        className="relative block w-full rounded-md overflow-hidden border border-white/10 hover:border-[var(--color-primary)] transition-colors disabled:cursor-not-allowed text-left"
        title={
          a.url ? 'Read the archived copy' : 'The archived file is missing'
        }
      >
        {a.thumbnailUrl ? (
          <img
            src={a.thumbnailUrl}
            alt={a.name}
            loading="lazy"
            className="w-full max-h-72 object-cover object-top bg-black"
          />
        ) : (
          <div
            className="w-full py-10 bg-black/40 text-center text-2xl"
            aria-hidden="true"
          >
            📄
          </div>
        )}
        <span className="absolute bottom-1 right-1 rounded bg-black/75 px-1.5 py-0.5 text-[11px] text-white">
          PDF
        </span>
      </button>
      {original}
      {reading && a.url && (
        <div
          className="fixed inset-0 z-50 bg-black/85 flex flex-col"
          role="dialog"
          aria-label={a.name}
        >
          <div className="flex items-center gap-3 px-4 py-2 text-sm text-white">
            <span className="truncate">{a.name}</span>
            {a.sourceUrl && (
              <a
                href={a.sourceUrl}
                target="_blank"
                rel="noreferrer"
                className="ml-auto shrink-0 text-xs underline text-white/70 hover:text-white"
              >
                Open original
              </a>
            )}
            <button
              type="button"
              onClick={() => setReading(false)}
              className={`${a.sourceUrl ? '' : 'ml-auto '}text-white/80 hover:text-white text-xl`}
              aria-label="Close"
            >
              ✕
            </button>
          </div>
          <div className="flex-1 min-h-0">
            <Suspense
              fallback={
                <div className="p-4 text-sm text-white/70">Opening…</div>
              }
            >
              <PdfViewer fileUrl={a.url} />
            </Suspense>
          </div>
        </div>
      )}
    </div>
  );
}

function YouTubeCard({ a }: { a: JournalAttachment }) {
  const [playing, setPlaying] = useState(false);
  const importing = a.importStatus === 'importing';

  // Only while the download is actually running, and only in this tab. The
  // registry is in-memory, so after a restart it answers `done` and the row's
  // own importStatus is the durable answer.
  const { data: progress } = useQuery({
    queryKey: ['journal', 'import', a.id],
    queryFn: () => api.journal.attachments.importStatus(a.id),
    enabled: importing,
    refetchInterval: 2000,
  });

  const duration = formatDuration(a.durationSeconds ?? null);

  if (a.importStatus === 'error') {
    return (
      <div className="rounded bg-black/30 px-3 py-2 text-xs text-[var(--color-error,#f87171)]">
        Could not download this video. {a.importError}
        <RetryButton id={a.id} />
      </div>
    );
  }

  if (importing) {
    return (
      <div className="rounded bg-black/30 px-3 py-3 text-xs text-[var(--color-text-muted)] flex items-center gap-2">
        <span className="animate-pulse" aria-hidden="true">
          ⏳
        </span>
        <span>
          {progress?.phase === 'downloading'
            ? 'Downloading the video…'
            : 'Looking the video up…'}
        </span>
      </div>
    );
  }

  if (playing && a.url) {
    return (
      <video
        src={a.url}
        controls
        autoPlay
        playsInline
        className="w-full max-h-96 rounded bg-black"
      />
    );
  }

  return (
    <div className="space-y-1">
      <button
        type="button"
        onClick={() => setPlaying(true)}
        disabled={!a.url}
        className="relative block w-full rounded-md overflow-hidden border border-white/10 hover:border-[var(--color-primary)] transition-colors disabled:cursor-not-allowed"
        title={a.url ? 'Play the archived copy' : 'The video file is missing'}
      >
        {a.thumbnailUrl ? (
          <img
            src={a.thumbnailUrl}
            alt={a.name}
            loading="lazy"
            className="w-full max-h-72 object-contain bg-black"
          />
        ) : (
          <div className="w-full py-10 bg-black/40 text-2xl" aria-hidden="true">
            ▶️
          </div>
        )}
        <span className="absolute inset-0 flex items-center justify-center">
          <span className="rounded-full bg-black/60 px-4 py-2 text-xl">▶</span>
        </span>
        {duration && (
          <span className="absolute bottom-1 right-1 rounded bg-black/75 px-1.5 py-0.5 text-[11px] text-white">
            {duration}
          </span>
        )}
      </button>
      {a.sourceUrl && (
        <a
          href={a.sourceUrl}
          target="_blank"
          rel="noreferrer"
          className="inline-block text-xs text-[var(--color-text-muted)] underline hover:text-[var(--color-text)]"
        >
          Watch on YouTube
        </a>
      )}
    </div>
  );
}

const KIND_ICONS: Record<JournalAttachment['kind'], string> = {
  audio: '🎙️',
  video: '🎬',
  image: '📷',
  file: '📎',
  youtube: '▶️',
  webpage: '🌐',
};

const DESCRIPTION_SEEN_KEY_PREFIX = 'journal-attachment-description-seen:';

/**
 * An attachment's AI-written text, collapsed once it has been read.
 *
 * `descriptionKind` is part of the storage key, not decoration: one recording
 * can carry both a transcript (what was said) and a description (what else was
 * audible), and a shared key would make opening either of them close the other
 * on the next load.
 */
/**
 * A Live Photo: the still, with its clip played over it while the pointer is
 * on it (or a finger is down). The clip is fetched only then — preload="none" —
 * and a browser that cannot decode it (Chrome and HEVC) simply keeps the still.
 */
function LivePhoto({
  still,
  motion,
  alt,
}: {
  still: string;
  motion: string;
  alt: string;
}) {
  const [playing, setPlaying] = useState(false);
  return (
    <span
      className="relative block h-full"
      onPointerEnter={() => setPlaying(true)}
      onPointerLeave={() => setPlaying(false)}
    >
      <img
        src={still}
        alt={alt}
        loading="lazy"
        className="h-full w-auto max-w-full object-contain"
      />
      {playing && (
        <video
          src={motion}
          autoPlay
          muted
          playsInline
          preload="none"
          onEnded={() => setPlaying(false)}
          onError={() => setPlaying(false)}
          className="absolute inset-0 h-full w-full object-contain"
        />
      )}
      <span className="absolute top-1 left-1 px-1 rounded text-[10px] font-semibold tracking-wide bg-black/50 text-white">
        LIVE
      </span>
    </span>
  );
}

/** "taken 3 Jul 2024" — only when it was taken on a different day than it was attached. */
function takenLabel(a: JournalAttachment): string | null {
  if (!a.capturedAt) return null;
  const taken = new Date(a.capturedAt);
  if (Number.isNaN(taken.getTime())) return null;
  if (taken.toDateString() === new Date(a.createdAt).toDateString())
    return null;
  return `taken ${taken.toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' })}`;
}

function AttachmentDescription({
  attachmentId,
  descriptionKind,
  label,
  children,
  textClassName,
}: {
  attachmentId: string;
  descriptionKind: 'image' | 'recording' | 'transcript';
  label: string;
  children: string;
  textClassName?: string;
}) {
  return (
    <CollapsibleText
      storageKey={`${DESCRIPTION_SEEN_KEY_PREFIX}${attachmentId}:${descriptionKind}`}
      label={label}
      textClassName={textClassName}
    >
      {children}
    </CollapsibleText>
  );
}

function AttachmentRow({
  attachment: a,
  editable,
  onRename,
  onDelete,
  onRotate,
  isRotating,
  imageRevision,
  onTranscribe,
  onDescribeAudio,
}: {
  attachment: JournalAttachment;
  editable: boolean;
  onRename: (name: string) => void;
  onDelete: () => void;
  onRotate: () => void;
  isRotating: boolean;
  imageRevision: number;
  onTranscribe: () => void;
  onDescribeAudio: () => void;
}) {
  const [name, setName] = useState(a.name);
  const [isSharing, setIsSharing] = useState(false);
  const [shareError, setShareError] = useState<string | null>(null);
  const [shareNotice, setShareNotice] = useState<string | null>(null);

  // Keep the field in step with the server after a refetch, but never while the
  // user is midway through typing a new name into it.
  useEffect(() => setName(a.name), [a.name]);

  const commitName = () => {
    const next = name.trim();
    if (!next || next === a.name) {
      setName(a.name);
      return;
    }
    onRename(next);
  };

  const lightbox = useLightbox();
  // `url` is absent until there are bytes to serve (a video still
  // downloading). Only an image reaches the rotation branch, and an image
  // always has one.
  const fileUrl = a.url ?? '';
  const imageUrl =
    a.kind === 'image' && imageRevision
      ? `${fileUrl}${fileUrl.includes('?') ? '&' : '?'}rotation=${imageRevision}`
      : fileUrl;
  const geoLink = a.kind === 'image' ? mapLink(a.latitude, a.longitude) : null;

  const shareImage = async () => {
    setShareError(null);
    setShareNotice(null);
    setIsSharing(true);
    try {
      const response = await fetch(imageUrl);
      if (!response.ok) throw new Error('Could not load the picture.');
      const blob = await response.blob();
      const extension =
        blob.type.split('/')[1]?.replace('jpeg', 'jpg') || 'jpg';
      const baseName = a.name.trim() || 'journal-picture';
      const filename = baseName.toLowerCase().endsWith(`.${extension}`)
        ? baseName
        : `${baseName}.${extension}`;
      const file = new File([blob], filename, { type: blob.type });
      const shareData = { files: [file], title: a.name };
      if (
        navigator.share &&
        (!navigator.canShare || navigator.canShare(shareData))
      ) {
        await navigator.share(shareData);
        return;
      }

      const desktopApi = (
        window as Window & {
          pywebview?: {
            api?: {
              copy_image?: (
                dataUrl: string
              ) => Promise<{ ok: boolean; error?: string }>;
            };
          };
        }
      ).pywebview?.api?.copy_image;
      if (!desktopApi) {
        throw new Error('Sharing pictures is not supported by this browser.');
      }
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result as string);
        reader.onerror = () => reject(new Error('Could not read the picture.'));
        reader.readAsDataURL(blob);
      });
      const result = await desktopApi(dataUrl);
      if (!result.ok)
        throw new Error(result.error || 'Could not copy the picture.');
      setShareNotice('Picture copied to clipboard.');
    } catch (e) {
      // Closing the native share sheet is an ordinary cancellation, not an
      // error the journal needs to keep showing under the picture.
      if ((e as Error).name !== 'AbortError') {
        setShareError((e as Error).message || 'Could not share the picture.');
      }
    } finally {
      setIsSharing(false);
    }
  };

  return (
    <div className="rounded border border-white/10 bg-white/5 px-3 py-2 space-y-2">
      <div className="text-sm text-[var(--color-text)] flex items-center gap-2">
        <span aria-hidden="true">{KIND_ICONS[a.kind] ?? '📎'}</span>
        <span className="truncate">{a.name}</span>
        <span className="ml-auto text-xs text-[var(--color-text-muted)] shrink-0">
          {formatBytes(a.size)}
        </span>
      </div>

      {/* preload="none" throughout: an entry can carry several clips and the
          Pocket 2 should not fetch any of them until one is actually played. */}
      {a.kind === 'audio' && a.url && (
        <audio src={a.url} controls preload="none" className="w-full" />
      )}
      {a.kind === 'video' && a.url && (
        <video
          src={a.url}
          poster={a.thumbnailUrl}
          controls
          playsInline
          preload="none"
          className="w-full max-h-96 rounded bg-black"
        />
      )}
      {a.kind === 'youtube' && <YouTubeCard a={a} />}
      {a.kind === 'webpage' && <WebPageCard a={a} />}
      {a.kind === 'image' && (
        <div className="flex items-center gap-2">
          {/* Fixed height, width follows the photo: a landscape shot in a
              portrait box was being cropped to its middle third. */}
          <button
            type="button"
            onClick={() => lightbox.open(imageUrl)}
            className="shrink-0 h-32 max-w-full rounded-md overflow-hidden border border-white/10 hover:border-[var(--color-primary)] transition-colors"
            title="View"
          >
            {a.motionUrl ? (
              <LivePhoto still={imageUrl} motion={a.motionUrl} alt={a.name} />
            ) : (
              <img
                src={imageUrl}
                alt={a.name}
                loading="lazy"
                className="h-full w-auto max-w-full object-contain"
              />
            )}
          </button>
          {takenLabel(a) && (
            <span
              className="text-xs text-[var(--color-text-muted)]"
              title="When this was taken"
            >
              {takenLabel(a)}
            </span>
          )}
          {geoLink && (
            <a
              href={geoLink}
              target="_blank"
              rel="noreferrer"
              className="text-xs text-[var(--color-text-muted)] underline hover:text-[var(--color-text)]"
            >
              🗺️ map
            </a>
          )}
        </div>
      )}
      <ImageLightbox src={lightbox.src} onClose={lightbox.close} />

      {editable && (
        <input
          value={name}
          onChange={e => setName(e.target.value)}
          onBlur={commitName}
          onKeyDown={e => {
            if (e.key === 'Enter') e.currentTarget.blur();
            if (e.key === 'Escape') setName(a.name);
          }}
          aria-label="What this attachment is about"
          placeholder="What is this about?"
          className="w-full bg-transparent text-sm text-[var(--color-text)] border border-white/10 rounded px-2 py-1 focus:outline-none focus:border-[var(--color-primary)]"
        />
      )}

      <div className="flex items-center gap-2">
        {/* No model reads an arbitrary blob, and the route refuses one — so a
            `file` gets no Transcribe button rather than one that 400s. */}
        {a.kind !== 'file' && a.kind !== 'webpage' && (
          <button
            type="button"
            onClick={onTranscribe}
            disabled={!canTranscribe(a)}
            className="px-2 py-1 text-xs rounded border border-white/10 text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:border-white/20 disabled:opacity-50"
          >
            {transcribeLabel(a)}
          </button>
        )}
        {(a.kind === 'audio' || a.kind === 'video') && (
          <button
            type="button"
            onClick={onDescribeAudio}
            disabled={!canDescribeAudio(a)}
            className="px-2 py-1 text-xs rounded border border-white/10 text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:border-white/20 disabled:opacity-50"
          >
            {describeAudioLabel(a)}
          </button>
        )}
        {a.url && (
          <a
            href={a.url}
            download
            className="text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
          >
            Download
          </a>
        )}
        {a.kind === 'image' && editable && (
          <button
            type="button"
            onClick={onRotate}
            disabled={isRotating}
            className="text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)] disabled:opacity-50"
            aria-label="Rotate image 90 degrees clockwise"
            title="Rotate 90° clockwise"
          >
            {isRotating ? 'Rotating…' : 'Rotate ↻'}
          </button>
        )}
        {a.kind === 'image' && (
          <button
            type="button"
            onClick={shareImage}
            disabled={isSharing}
            className="text-xs text-[var(--color-text-muted)] hover:text-[var(--color-text)] disabled:opacity-50"
          >
            {isSharing ? 'Sharing…' : 'Share'}
          </button>
        )}
        {editable && (
          <button
            type="button"
            onClick={onDelete}
            className="ml-auto text-xs text-red-400 hover:text-red-300"
          >
            Delete
          </button>
        )}
      </div>

      {shareError && (
        <div className="px-2 py-1 rounded bg-red-500/10 border border-red-500/20 text-xs text-red-400">
          {shareError}
        </div>
      )}
      {shareNotice && (
        <div className="px-2 py-1 rounded bg-white/5 border border-white/10 text-xs text-[var(--color-text-muted)]">
          {shareNotice}
        </div>
      )}

      {a.transcriptStatus === 'error' && a.transcriptError && (
        <div className="px-2 py-1 rounded bg-red-500/10 border border-red-500/20 text-xs text-red-400">
          {a.transcriptError}
        </div>
      )}

      {a.transcript && a.kind === 'image' && (
        <AttachmentDescription
          attachmentId={a.id}
          descriptionKind="image"
          label="Image description"
        >
          {a.transcript}
        </AttachmentDescription>
      )}

      {a.transcript && a.kind !== 'image' && (
        <AttachmentDescription
          attachmentId={a.id}
          descriptionKind="transcript"
          label={a.kind === 'webpage' ? 'Page text' : 'Transcript'}
          // Speech-to-text of the user's recording; a page or a YouTube
          // video's words are not theirs.
          textClassName={
            a.kind === 'webpage' || a.kind === 'youtube' ? '' : 'text-speech'
          }
        >
          {a.transcript}
        </AttachmentDescription>
      )}

      {a.descriptionStatus === 'error' && a.descriptionError && (
        <div className="px-2 py-1 rounded bg-red-500/10 border border-red-500/20 text-xs text-red-400">
          {a.descriptionError}
        </div>
      )}

      {/* A watched video's summary is not folded away. Every other AI block
          here describes something the reader can see for themselves; this one
          is the only account of twenty minutes they may not have time to
          rewatch, and it is two sentences long. The transcript above it stays
          collapsible, because that one is the full text. */}
      {a.description && a.kind === 'youtube' && (
        <div className="bg-white/5 rounded px-3 py-2 text-sm text-[var(--color-text-muted)]">
          <div className="text-xs uppercase tracking-wide opacity-60 mb-1">
            What the video says
          </div>
          <div className="whitespace-pre-wrap italic">{a.description}</div>
        </div>
      )}

      {a.description && a.kind !== 'image' && a.kind !== 'youtube' && (
        <AttachmentDescription
          attachmentId={a.id}
          descriptionKind="recording"
          label="Recording description"
        >
          {a.description}
        </AttachmentDescription>
      )}
    </div>
  );
}
