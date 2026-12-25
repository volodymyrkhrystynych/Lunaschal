import { RecordingButton } from './RecordingButton';
import { WatchedVideos } from './WatchedVideos';
import {
  queueJournalLink,
  subscribeQueuedJournalLinks,
  takeQueuedJournalLinks,
} from '../lib/journalLinkInbox';
import { TagPill } from './TagPill';
import {
  useState,
  useEffect,
  useMemo,
  useRef,
  memo,
  lazy,
  Suspense,
} from 'react';
import { useDraftState } from '@/hooks/useDraftState';
import {
  useQuery,
  useInfiniteQuery,
  useMutation,
  useQueryClient,
} from '@tanstack/react-query';
import { api } from '../hooks/api';
import { ulid } from '../lib/ulid';
import { commuteLine, daySummary, whereaboutsLine } from '../lib/whereabouts';
import {
  enqueueJournalLink,
  useJournalCreate,
  useJournalUpdate,
} from '../offline/mutationDefaults';
import { storePhoto } from '../offline/photoStore';
import { enqueueJournalAttachment } from '../offline/photoQueue';
import { buildFeed, type FeedItem } from '../lib/journalFeed';
import { computeEventGroupSpans } from '../lib/journalEventGroups';
import { eventTimeLabel } from '../lib/calendar';
import { localDayKey } from '../lib/dates';
import { formatDateTime, formatDay, formatDayTime } from '../lib/dateFormats';
import {
  categoryRingBoxShadow,
  parseCategoryTags,
} from '../lib/calendarCategories';
import { isBreak, parseProposedTodos } from '../lib/chatSegments';
import type { ProposedTodo } from '../hooks/api';
import { formatCompletedAt } from '../lib/todos';
import {
  defaultNameFor,
  filesFromTransfer,
  isVoiceOnlyEntry,
  rejectedFilesMessage,
} from '../lib/journalAttachments';
import { AttachmentButtons } from './AttachmentButtons';
import { ChatClips, clipAttachments, photoAttachments } from './Chat/ChatClips';
import { ImageLightbox, useLightbox } from './ImageLightbox';
import { ItemCard } from './ItemCard';
import { JournalAttachments } from './JournalAttachments';
import { EntryWeatherLine } from './EntryWeatherLine';
import { MessageMarkdown } from './MessageMarkdown';
import type {
  DatedConversation,
  JournalEntry,
  JournalNewspaper,
  JournalLocationDay,
  JournalTimelapse,
  JournalPaper,
  JournalStudySource,
  JournalVoiceDraft,
  FoodJournalItem,
  SpendingEntry,
  TaskEvent,
} from '../hooks/api';
import {
  ratingStars,
  foodTitle,
  mapLink,
  parseTags,
  hasRunningMealTranscript,
} from '../lib/food';
import { useShortcutScope } from '../shortcuts/ShortcutProvider';
import { useListSelection } from '../shortcuts/useListSelection';
import { AuthoredText } from './AuthoredText';
import { journalContentFallback } from '../lib/authorship';
import { useClipStage } from '../hooks/useClipStage';
import { ClipStrip } from './ClipRecorder';
import { MealClips, visualMedia } from './Food/MealClips';
import {
  isCompactSpending,
  spendingAmountLabel,
  spendingTitle,
} from '../lib/spending';
import { UndoRotation } from './UndoRotation';
import { LoadingState, ErrorBanner } from './LoadStates';

// Opened straight from the feed rather than by sending the user to the
// Newspapers tab to find the day again — the reader is a full-screen overlay
// with no tab of its own, so the journal can host it as well as anything.
// Lazy because it pulls in pdf.js, which the journal otherwise never loads.
const NewspaperReader = lazy(() =>
  import('./NewspaperReader').then(module => ({
    default: module.NewspaperReader,
  }))
);

interface JournalProps {
  /** Navigate to the fanfic reader (chip on entries linked to a fic chapter). */
  onOpenFic?: (target: { ficId: string; chapterId?: string }) => void;
  /** Navigate to the Ideas tab (chip on entries dictated as an idea). */
  onOpenIdea?: (target: { ideaId: string }) => void;
  /**
   * Scroll to and highlight one entry — the Ideas tab's link back to the
   * recording an idea was captured from. Cleared through `onTargetConsumed`.
   */
  target?: { entryId: string } | null;
  onTargetConsumed?: () => void;
}

/** How long a linked-to entry stays outlined after being scrolled to. */
const HIGHLIGHT_MS = 2500;
/**
 * How many extra pages to pull while looking for a linked-to entry. The feed
 * loads fifty at a time and the entry being linked to is nearly always recent
 * (an idea's recording is the entry it just created), so this is a bound on a
 * rare miss rather than a real search — hunting to the bottom of a years-long
 * journal to underline one row is not worth the requests.
 */
const TARGET_PAGE_LIMIT = 4;

const JOURNAL_PAGE_SIZE = 50;

/**
 * A file waiting in the compose box for the entry it belongs to to exist.
 *
 * Pictures and pasted files only. A clip recorded here never becomes one of
 * these — it stays in `recordingStore` and is tracked by `useClipStage`, which
 * is what lets it be uploaded straight from the device rather than being read
 * back into a `File` first.
 */
interface StagedFile {
  file: File;
}

// Long enough to swallow a burst of typing, short enough that a pause feels
// like a search rather than a delay.
const SEARCH_DEBOUNCE_MS = 250;

export function Journal({
  onOpenFic,
  onOpenIdea,
  target,
  onTargetConsumed,
}: JournalProps = {}) {
  // Two pieces of state, deliberately. `searchInput` is what the field shows
  // and updates on every keystroke; `searchQuery` is what the query key uses and
  // lags it by DEBOUNCE_MS. They were one, which meant one FTS request per
  // character typed — and, offline, one paused mutation-free query per character
  // too. The field stays fully responsive either way.
  const [searchInput, setSearchInput] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedCuratedTagId, setSelectedCuratedTagId] = useState<
    string | null
  >(null);
  const [showTranscriptions, setShowTranscriptions] = useState(false);
  const [showWatched, setShowWatched] = useState(false);
  const [copiedTranscriptionId, setCopiedTranscriptionId] = useState<
    string | null
  >(null);
  const [editingId, setEditingId] = useDraftState<string | null>(
    'journal:editing',
    null
  );
  const [editContent, setEditContent] = useDraftState(
    'journal:edit:content',
    ''
  );
  const [editTitle, setEditTitle] = useDraftState('journal:edit:title', '');
  const [showNewEntry, setShowNewEntry] = useDraftState(
    'journal:composing',
    false
  );
  // The compose box's own text and staged files live in NewEntryComposer, not
  // here. Keeping them on Journal meant every keystroke re-rendered the whole
  // feed — see the comment on that component.
  const [stagedUploadError, setStagedUploadError] = useState<string | null>(
    null
  );
  const [showDelete, setShowDelete] = useState(false);
  // Recording into the entry being edited. Only one entry is editable at a
  // time, so one stage serves the whole list — it reads the open entry's id
  // out of the target on every call rather than caching it, because "which
  // entry is open" changes underneath a long-lived hook.
  //
  // It used to fetch the transcript in the browser and append it to the
  // textarea before the clip was even stored, so a second thought had to wait
  // out a CPU transcription of the first. Now stopping stages the clip, the
  // clips go up when the editor closes, and the server appends their
  // transcripts to the entry in order.
  const editClips = useClipStage({
    kind: 'journal',
    entryId: editingId ?? undefined,
  });
  const [polishingFor, setPolishingFor] = useState<string | null>(null);
  const [polishError, setPolishError] = useState<{
    id: string;
    message: string;
  } | null>(null);
  const feedScrollRef = useRef<HTMLDivElement>(null);
  const loadMoreRef = useRef<HTMLDivElement>(null);
  const queryClient = useQueryClient();

  const { data: curatedTags } = useQuery({
    queryKey: ['curatedTags'],
    queryFn: api.curatedTags.list,
  });

  // Clips from the STT listener's Journal hotkey, mid multi-model
  // transcription or stuck in error — a 'done' draft has already become a
  // normal entry in the feed below and drops out of this list server-side.
  // Refetched by the journal SSE stream's invalidation (queryKey starts with
  // 'journal', so the existing ['journal'] invalidation already covers it).
  const { data: voiceDrafts } = useQuery({
    queryKey: ['journal', 'voiceDrafts'],
    queryFn: api.journal.voiceDrafts.list,
  });

  useEffect(() => {
    // Clearing the box should feel instant — there is nothing to wait for.
    if (!searchInput) {
      setSearchQuery('');
      return;
    }
    const t = setTimeout(() => setSearchQuery(searchInput), SEARCH_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [searchInput]);

  const isSearching = !!searchQuery;

  // Plain/tag-filtered list is infinite-scrolled a page at a time; FTS search is
  // a single capped result set.
  const {
    data: listData,
    isLoading: listLoading,
    fetchNextPage,
    hasNextPage,
    isFetchingNextPage,
  } = useInfiniteQuery({
    queryKey: ['journal', { curatedTagId: selectedCuratedTagId }],
    queryFn: ({ pageParam }) =>
      api.journal.list({
        curatedTagId: selectedCuratedTagId ?? undefined,
        limit: JOURNAL_PAGE_SIZE,
        offset: pageParam,
      }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) =>
      lastPage.length < JOURNAL_PAGE_SIZE
        ? undefined
        : allPages.length * JOURNAL_PAGE_SIZE,
    enabled: !isSearching,
  });

  const { data: searchResults, isLoading: searchLoading } = useQuery({
    queryKey: ['journal', 'search', searchQuery],
    queryFn: () => api.journal.search(searchQuery),
    enabled: isSearching,
  });

  // Memoized: `pages.flat()` mints a new array on every render, and every
  // derivation below keys off this identity. Without it nothing downstream can
  // ever be cached, however carefully its own deps are written.
  const entries = useMemo(
    () => (isSearching ? searchResults : listData?.pages.flat()),
    [isSearching, searchResults, listData]
  );
  const isLoading = isSearching ? searchLoading : listLoading;

  // Transcriptions only interleave in the plain chronological view — FTS search
  // doesn't cover them and a tag-filtered view is a curation context.
  const transcriptionsVisible =
    showTranscriptions && !searchQuery && !selectedCuratedTagId;

  const { data: transcriptions } = useQuery({
    queryKey: ['transcriptions'],
    queryFn: () => api.transcriptions.list(),
    enabled: transcriptionsVisible,
  });

  // Past days' chats interleave in the plain chronological view (like
  // transcriptions), collapsed by default. Not in search / tag-filtered views.
  const conversationsVisible = !searchQuery && !selectedCuratedTagId;

  const { data: chatConversations } = useQuery({
    queryKey: ['chat', 'journal-conversations'],
    queryFn: () => api.chat.journalConversations(),
    enabled: conversationsVisible,
  });

  // Archived papers (drawings) interleave in the plain chronological view too.
  const papersVisible = !searchQuery && !selectedCuratedTagId;
  const { data: journalPapers } = useQuery({
    queryKey: ['paper', 'journal'],
    queryFn: () => api.paper.journal(),
    enabled: papersVisible,
  });

  // Food-log entries interleave in the plain chronological view too.
  const foodVisible = !searchQuery && !selectedCuratedTagId;
  const { data: journalFood } = useQuery({
    queryKey: ['food', 'journal'],
    queryFn: () => api.food.journal(),
    enabled: foodVisible,
    // Same reason as the Food log's own list: a meal clip's transcript lands on
    // a background worker, with nothing on this side to invalidate from.
    refetchInterval: q =>
      hasRunningMealTranscript(q.state.data) ? 4000 : false,
  });

  // Purchases, typed or captured as receipts, under the same rule as food. A
  // receipt is read on a background worker, so poll while one is.
  const { data: journalSpending } = useQuery({
    queryKey: ['spending', 'journal'],
    queryFn: () => api.spending.journal(),
    enabled: foodVisible,
    refetchInterval: q => (q.state.data?.some(p => p.reading) ? 4000 : false),
  });

  // Study sources filed into the Journal: one card per sitting, carrying the
  // source, its paper's pages and its Notebook note together.
  const studyVisible = !searchQuery && !selectedCuratedTagId;
  const { data: journalStudy } = useQuery({
    queryKey: ['study', 'journal'],
    queryFn: () => api.study.journal(),
    enabled: studyVisible,
  });

  // Archived newspaper issues interleave too, each a link into the reader.
  const newspapersVisible = !searchQuery && !selectedCuratedTagId;
  const { data: journalNewspapers } = useQuery({
    queryKey: ['newspapers', 'journal'],
    queryFn: () => api.newspapers.journalIssues(),
    enabled: newspapersVisible,
  });
  // A map per day the phone recorded where you went, pinned with that day's
  // located entries (backend/location/days.py).
  const locationVisible = !searchQuery && !selectedCuratedTagId;
  const { data: journalLocation } = useQuery({
    queryKey: ['location', 'journal'],
    queryFn: () => api.location.journal(),
    enabled: locationVisible,
  });
  // Each finished month's movement as a video (backend/location/timelapse.py).
  const { data: journalTimelapses } = useQuery({
    queryKey: ['location', 'timelapses'],
    queryFn: () => api.location.timelapses(),
    enabled: locationVisible,
  });

  const [readingIssue, setReadingIssue] = useState<JournalNewspaper | null>(
    null
  );

  // Task completions/deletions surface as small notifications in the feed.
  const taskEventsVisible = !searchQuery && !selectedCuratedTagId;
  const { data: taskEvents } = useQuery({
    queryKey: ['taskEvents'],
    queryFn: () => api.tasks.events(),
    enabled: taskEventsVisible,
  });

  // Calendar events whose time window covers the currently-loaded entries,
  // so a transcribed/tagged event can wrap the journal entries written
  // during it in a colored border (journalEventGroups.ts). Ranged off
  // whatever's actually loaded rather than a fixed window, since the feed is
  // infinite-scrolled by page count, not by date.
  const eventsVisible = !searchQuery && !selectedCuratedTagId;
  // A reduce, not `Math.min(...times)`: the feed is unbounded (infinite scroll,
  // 50 entries a page) and spreading thousands of arguments into a call is both
  // slow and, past the engine's argument limit, a RangeError. Memoized because
  // it walks every loaded entry and allocates a Date for each.
  const [eventsRangeStart, eventsRangeEnd] = useMemo(() => {
    let min = Infinity;
    let max = -Infinity;
    for (const e of entries ?? []) {
      // `createdAt` is optional on JournalEntry — an optimistically inserted
      // row can be in the list before the server has stamped one. Skip rather
      // than let an Invalid Date poison the range and blank the whole overlay.
      if (!e.createdAt) continue;
      const t = new Date(e.createdAt).getTime();
      if (!Number.isFinite(t)) continue;
      if (t < min) min = t;
      if (t > max) max = t;
    }
    if (min === Infinity) return [null, null] as const;
    return [localDayKey(new Date(min)), localDayKey(new Date(max))] as const;
  }, [entries]);
  const { data: calendarEvents } = useQuery({
    queryKey: ['calendar', 'journal-range', eventsRangeStart, eventsRangeEnd],
    queryFn: () => api.calendar.listByRange(eventsRangeStart!, eventsRangeEnd!),
    enabled: eventsVisible && !!eventsRangeStart && !!eventsRangeEnd,
  });

  // --- linked-to entry (the Ideas tab's "Journal entry ›") -------------------
  //
  // Held in state rather than read from the prop: the prop is consumed on
  // arrival (so returning to the tab later doesn't jump the feed again), while
  // the hunt below may still need a page or two to find the row.
  // A recovered edit can be on an older page; reuse the linked-entry hunt to
  // load and reveal it rather than leave its restored textarea off screen.
  const [targetEntryId, setTargetEntryId] = useState<string | null>(editingId);
  const [highlightId, setHighlightId] = useState<string | null>(null);
  const targetPagesRef = useRef(0);

  useEffect(() => {
    if (!target) return;
    // Search hides most of the feed; a link into it has to land in the plain
    // chronological view or the row it points at may not be there at all.
    setSearchInput('');
    setSelectedCuratedTagId(null);
    setTargetEntryId(target.entryId);
    targetPagesRef.current = 0;
    onTargetConsumed?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [target]);

  useEffect(() => {
    if (!targetEntryId) return;
    // Nothing has been rendered yet — the feed is still loading its first page.
    // Giving up here would be the common case, not the rare one: this effect
    // runs the moment the target arrives, which is before any entry exists.
    if (!entries) return;
    const el = document.querySelector<HTMLElement>(
      `[data-journal-entry="${targetEntryId}"]`
    );
    if (el) {
      el.scrollIntoView({ block: 'center' });
      setHighlightId(targetEntryId);
      setTargetEntryId(null);
      const t = setTimeout(() => setHighlightId(null), HIGHLIGHT_MS);
      return () => clearTimeout(t);
    }
    // Not on the pages loaded so far. Pull another one and look again — the
    // effect re-runs when `entries` grows.
    if (
      hasNextPage &&
      !isFetchingNextPage &&
      targetPagesRef.current < TARGET_PAGE_LIMIT
    ) {
      targetPagesRef.current += 1;
      fetchNextPage();
      return;
    }
    if (!isFetchingNextPage) setTargetEntryId(null);
  }, [targetEntryId, entries, hasNextPage, isFetchingNextPage, fetchNextPage]);

  useEffect(() => {
    const es = new EventSource('/api/journal/events');
    es.onmessage = () =>
      queryClient.invalidateQueries({ queryKey: ['journal'] });
    return () => es.close();
  }, [queryClient]);

  // Infinite scroll: load the next page when the sentinel nears the viewport.
  useEffect(() => {
    if (isSearching) return;
    if (typeof IntersectionObserver === 'undefined') return;
    const sentinel = loadMoreRef.current;
    const root = feedScrollRef.current;
    if (!sentinel || !root) return;
    const io = new IntersectionObserver(
      ([e]) => {
        if (e.isIntersecting && hasNextPage && !isFetchingNextPage) {
          fetchNextPage();
        }
      },
      { root, rootMargin: '400px' }
    );
    io.observe(sentinel);
    return () => io.disconnect();
  }, [isSearching, hasNextPage, isFetchingNextPage, fetchNextPage]);

  // Offline-queueable: optimistic insert + reconciling invalidation live in the
  // registered mutation defaults. The UI reset must happen on submit, NOT in
  // onSuccess — offline the mutation is paused and onSuccess never fires until
  // reconnect, which would leave the compose box open (showing a duplicate of
  // the entry the optimistic insert already added to the feed).
  const createEntry = useJournalCreate();
  const updateEntry = useJournalUpdate();

  const submitNewEntry = (
    id: string,
    content: string,
    staged: StagedFile[],
    clipCount: number,
    links: string[] = []
  ) => {
    // Fired first, so it is first into JOURNAL_LANE and the entry exists before
    // anything is hung off it — online *and* on a queue replayed after a
    // reload, where the two would otherwise race.
    createEntry.mutate({
      id,
      content,
      // Tells the server files are coming, so the title waits for their
      // captions instead of being generated from the text alone milliseconds
      // from now. Clips count too: a title generated before the recordings
      // have been transcribed is a title for an entry that was still empty.
      // Links count for the same reason, and they are why the server's wait
      // has a second, much longer cap: a video is titled from what it turns
      // out to be about, so the title waits for the download and the summary
      // that follows it (backend/routes/journal.py's `_attachments_settled`).
      pendingAttachments: staged.length + clipCount + links.length || undefined,
      // No location: the server places the entry where the phone's trail was
      // at that moment (backend/journal/location.py), which is where the
      // desktop is too — the phone is always beside it.
    });
    setStagedUploadError(null);
    setShowNewEntry(false);
    if (staged.length) void queueStagedFiles(id, staged);
    if (links.length) queueStagedLinks(id, links);
  };

  /**
   * Hand the composer's YouTube links to the durable queue.
   *
   * Queued rather than fetched, and that is the whole point: the link route
   * answers 404 until its entry exists, and a bare request fired in the same
   * tick as the create raced it — "the video link could not be attached: Entry
   * not found", for an entry already visible in the feed. The mutation shares
   * `JOURNAL_LANE` with the create started just above, so it goes second; and
   * offline it pauses alongside it rather than failing. The id is minted here
   * so a replay is a no-op server-side rather than a second copy of the video.
   *
   * Not awaited, like the staged files below: a paused link settles whenever
   * this device next has signal, which is not something to hold the UI on.
   */
  const queueStagedLinks = (entryId: string, links: string[]) => {
    for (const url of links) {
      void enqueueJournalLink(queryClient, {
        attachmentId: ulid(),
        entryId,
        url,
      }).catch(e => {
        setStagedUploadError(
          `The entry was saved, but the video link could not be attached: ` +
            `${(e as Error).message || 'request failed'}`
        );
      });
    }
  };

  /**
   * Put the composer's staged files on the device, then hand them to the
   * durable queue.
   *
   * This used to be a bare `fetch` per file inside the create's `onSuccess`:
   * no retry, no persistence, and an abort on the first failure. The files
   * lived only in the composer's React state, so a bad connection or a tab the
   * OS reaped lost them outright — while the recording staged beside them came
   * back, because `recordingStore` had been holding it all along. Now both
   * halves keep the same promise: the bytes are on the device before anything
   * is attempted, and are let go of only once the server has confirmed them.
   *
   * Not awaited by its caller. The entry is already in the feed and the
   * composer is already closed; waiting here would park the UI on an upload
   * that is allowed to take until the next time the phone has signal.
   */
  const queueStagedFiles = async (entryId: string, files: StagedFile[]) => {
    for (const staged of files) {
      try {
        const attachmentId = ulid();
        await storePhoto(attachmentId, staged.file, 'journal', entryId);
        void enqueueJournalAttachment(
          queryClient,
          attachmentId,
          entryId,
          defaultNameFor(staged.file.name)
        );
      } catch (e) {
        // The only failure left that the user can act on: the file could not be
        // read off the device at all (a revoked picker reference, or an
        // iCloud-optimized photo whose full-size original never came down).
        // Everything after this point is the queue's problem, and it retries.
        setStagedUploadError(
          `The entry was saved, but "${staged.file.name || 'an attachment'}" ` +
            `could not be attached: ${(e as Error).message || 'upload failed'}`
        );
      }
    }
  };

  /**
   * Close the editor, sending whatever was recorded into it.
   *
   * Clips commit on Cancel as well as Save, deliberately. The entry already
   * exists, so there is nothing for a clip to be "not saved" into — and
   * discarding a recording because the text edit beside it was abandoned is
   * exactly the kind of silent audio loss the durable path exists to refuse. A
   * clip that really is unwanted is thrown away from its own chip.
   */
  const closeEditor = () => {
    void editClips.commit();
    editClips.reset();
    setEditingId(null);
    setEditContent('');
    setEditTitle('');
  };

  const submitEdit = (id: string) => {
    updateEntry.mutate({ id, content: editContent, title: editTitle });
    closeEditor();
  };

  const deleteEntry = useMutation({
    mutationFn: (id: string) => api.journal.delete(id),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['journal'] }),
  });

  const deleteTranscription = useMutation({
    mutationFn: (id: string) => api.transcriptions.delete(id),
    onSuccess: () =>
      queryClient.invalidateQueries({ queryKey: ['transcriptions'] }),
  });

  const copyTranscription = async (id: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      // navigator.clipboard needs a secure context; fall back for webviews that deny it
      const ta = document.createElement('textarea');
      ta.value = text;
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    setCopiedTranscriptionId(id);
    setTimeout(
      () => setCopiedTranscriptionId(cur => (cur === id ? null : cur)),
      1500
    );
  };

  const polishEntry = useMutation({
    mutationFn: (id: string) => api.journal.polish(id),
    onMutate: id => {
      setPolishingFor(id);
      setPolishError(null);
    },
    onSettled: () => setPolishingFor(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ['journal'] }),
    // A polish runs on the local llama-server, which is often simply not up.
    // Without this the button just stopped saying "Polishing..." and nothing
    // else happened, which read as a broken button rather than an offline model.
    onError: (err, id) =>
      setPolishError({
        id,
        message: (err as Error).message || 'Polish failed',
      }),
  });

  const { selIndex, next, prev, isSelected, scrollSelectedIntoView } =
    useListSelection(entries?.length, 1);

  useShortcutScope(1, {
    next,
    prev,
    create: () => setShowNewEntry(true),
    drillIn: () => {
      const entry = entries?.[selIndex];
      if (!entry) return false;
      setEditingId(entry.id);
      setEditContent(entry.content);
      setEditTitle(entry.title ?? '');
      return true;
    },
    drillOut: () => {
      if (!editingId) return false;
      closeEditor();
      return true;
    },
  });

  // formatDateTime, not a locally-constructed formatter. This is called once
  // per row and used to build a fresh Intl.DateTimeFormat every time — the
  // single largest per-render cost of the feed on the iPhone.
  const formatDate = formatDateTime;

  // An n-way merge sort over six unbounded lists, with a `new Date` per
  // comparison. It depends on nothing the user is typing, so it has no business
  // re-running when they type.
  const feedItems = useMemo(
    () =>
      buildFeed(
        entries ?? [],
        transcriptionsVisible ? (transcriptions ?? []) : [],
        conversationsVisible ? (chatConversations ?? []) : [],
        papersVisible ? (journalPapers ?? []) : [],
        foodVisible ? (journalFood ?? []) : [],
        taskEventsVisible ? (taskEvents ?? []) : [],
        newspapersVisible ? (journalNewspapers ?? []) : [],
        studyVisible ? (journalStudy ?? []) : [],
        locationVisible ? (journalLocation ?? []) : [],
        foodVisible ? (journalSpending ?? []) : [],
        locationVisible ? (journalTimelapses ?? []) : []
      ),
    [
      entries,
      transcriptionsVisible,
      transcriptions,
      conversationsVisible,
      chatConversations,
      papersVisible,
      journalPapers,
      foodVisible,
      journalFood,
      taskEventsVisible,
      taskEvents,
      newspapersVisible,
      journalNewspapers,
      studyVisible,
      journalStudy,
      locationVisible,
      journalLocation,
      journalSpending,
      journalTimelapses,
    ]
  );
  // Calendar events whose window covers a run of feedItems, rendered as a
  // colored border wrapping that run — see journalEventGroups.ts. This is a
  // read-only overlay computed from feedItems, never a change to it, so
  // entryIndex/keyboard selection below is untouched.
  //
  // Memoized together with the two lookups built from it: the span computation
  // is O(events x feed) with a Date parse per item and a JSON.parse of each
  // event's category tags, and the Map/Set are pure functions of its result.
  const { spanByStartIndex, indexInSpan } = useMemo(() => {
    const spans = computeEventGroupSpans(
      feedItems,
      eventsVisible ? (calendarEvents ?? []) : []
    );
    const byStart = new Map(spans.map(s => [s.startIndex, s]));
    const covered = new Set<number>();
    for (const s of spans) {
      for (let i = s.startIndex; i <= s.endIndex; i++) covered.add(i);
    }
    return { spanByStartIndex: byStart, indexInSpan: covered };
  }, [feedItems, eventsVisible, calendarEvents]);

  const renderFeedItem = (item: FeedItem) => {
    if (item.kind === 'conversation') {
      return (
        <SavedChatItem
          key={item.conversation.id}
          conversation={item.conversation}
        />
      );
    }
    if (item.kind === 'paper') {
      return <JournalPaperItem key={item.paper.id} paper={item.paper} />;
    }
    if (item.kind === 'study') {
      return <JournalStudyItem key={item.study.id} study={item.study} />;
    }
    if (item.kind === 'food') {
      return <JournalFoodItem key={item.food.id} food={item.food} />;
    }
    if (item.kind === 'spending') {
      return (
        <JournalSpendingItem key={item.spending.id} entry={item.spending} />
      );
    }
    if (item.kind === 'timelapse') {
      return (
        <JournalTimelapseItem
          key={`timelapse-${item.timelapse.month}`}
          timelapse={item.timelapse}
        />
      );
    }
    if (item.kind === 'location') {
      return (
        <JournalLocationItem
          key={`location-${item.location.date}`}
          day={item.location}
        />
      );
    }
    if (item.kind === 'newspaper') {
      return (
        <JournalNewspaperItem
          key={`newspaper-${item.newspaper.date}`}
          newspaper={item.newspaper}
          onOpen={() => setReadingIssue(item.newspaper)}
        />
      );
    }
    if (item.kind === 'taskEvent') {
      return (
        <JournalTaskEventItem
          key={item.taskEvent.id}
          event={item.taskEvent}
          formatDate={formatDate}
        />
      );
    }
    if (item.kind === 'transcription') {
      const t = item.transcription;
      return (
        <ItemCard
          key={t.id}
          className="opacity-70"
          title={
            <div className="flex items-baseline gap-2 min-w-0">
              <span className="text-sm text-[var(--color-text-muted)] shrink-0">
                {formatDate(t.createdAt)}
              </span>
              {t.app && (
                <span className="px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] bg-white/5 truncate">
                  {t.app}
                  {t.detail && ` · ${t.detail}`}
                </span>
              )}
            </div>
          }
          titleActions={
            <>
              <button
                onClick={() => copyTranscription(t.id, t.text)}
                className="text-sm text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
              >
                {copiedTranscriptionId === t.id ? 'Copied!' : 'Copy'}
              </button>
              {showDelete && (
                <button
                  onClick={() => deleteTranscription.mutate(t.id)}
                  className="text-sm text-red-400 hover:text-red-300"
                >
                  Delete
                </button>
              )}
            </>
          }
          body={
            <div className="text-sm text-[var(--color-text-muted)] italic whitespace-pre-wrap">
              {t.text}
            </div>
          }
        />
      );
    }
    const { entry, entryIndex: idx } = item;
    // Parsed once. The tag row used to `JSON.parse(entry.tags)` twice per entry
    // per render — once to decide whether to show the row at all, once to fill
    // it — and this whole function ran for every entry on every keystroke.
    const aiTags = parseTags(entry.tags);
    const entryMap = mapLink(entry.latitude ?? null, entry.longitude ?? null);
    return (
      <div
        key={entry.id}
        data-journal-entry={entry.id}
        ref={scrollSelectedIntoView(idx)}
        className={`p-4 bg-[var(--color-surface)] rounded-lg border ${
          isSelected(idx)
            ? 'border-[var(--color-primary)]'
            : highlightId === entry.id
              ? 'border-[var(--color-accent)]'
              : 'border-white/10'
        }`}
      >
        <div className="flex items-start justify-between mb-2">
          <div className="flex flex-col min-w-0">
            <span className="text-sm text-[var(--color-text-muted)]">
              {formatDate(entry.createdAt)}
            </span>
            <EntryWeatherLine weather={entry.weather} />
          </div>
          <div className="flex gap-2">
            {entry.rawContent && (
              <button
                onClick={() => polishEntry.mutate(entry.id)}
                disabled={polishingFor === entry.id}
                className="text-sm text-[var(--color-text-muted)] hover:text-[var(--color-text)] disabled:opacity-50"
              >
                {polishingFor === entry.id ? 'Polishing...' : 'Polish'}
              </button>
            )}
            <button
              onClick={() => {
                setEditingId(entry.id);
                setEditContent(entry.content);
                setEditTitle(entry.title ?? '');
              }}
              className="text-sm text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
            >
              Edit
            </button>
            {showDelete && (
              <button
                onClick={() => deleteEntry.mutate(entry.id)}
                className="text-sm text-red-400 hover:text-red-300"
              >
                Delete
              </button>
            )}
          </div>
        </div>

        {polishError?.id === entry.id && (
          <div className="mb-2 px-3 py-2 bg-red-500/10 border border-red-500/20 rounded text-sm text-red-400">
            {polishError.message} — the entry was left unchanged.
          </div>
        )}

        {editingId === entry.id ? (
          <div>
            {/* Wrapping the fields makes the whole editor a paste/drop
                target — see JournalAttachments. */}
            <JournalAttachments
              entryId={entry.id}
              attachments={entry.attachments}
              editable
            >
              <input
                value={editTitle}
                onChange={e => setEditTitle(e.target.value)}
                placeholder="Entry title..."
                onKeyDown={e => {
                  if (e.key === 'Escape') closeEditor();
                }}
                className="w-full bg-transparent text-[var(--color-text)] font-medium focus:outline-none border border-white/10 rounded p-2 mb-2"
              />
              <textarea
                value={editContent}
                onChange={e => setEditContent(e.target.value)}
                rows={4}
                autoFocus
                onKeyDown={e => {
                  if (e.key === 'Escape') closeEditor();
                }}
                className="w-full bg-transparent text-[var(--color-text)] resize-none focus:outline-none border border-white/10 rounded p-2"
              />
            </JournalAttachments>
            {isVoiceOnlyEntry(entry) && (
              <MergeIntoPicker
                entry={entry}
                // Through closeEditor like every other way out, so a clip
                // recorded before the merge is handed over rather than left
                // staged under whichever entry is opened next.
                onMerged={closeEditor}
              />
            )}
            <ClipStrip stage={editClips} testId="journal-edit" />
            <div className="flex items-center gap-2 mt-2">
              <RecordingButton
                status={editClips.status}
                starting={editClips.starting}
                onClick={editClips.toggle}

                title="Record — the clip is attached to this entry and transcribed into it once you close the editor"
                testId="journal-edit-record"
              />
              <button
                onClick={closeEditor}
                className="ml-auto px-3 py-1 text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
              >
                Cancel
              </button>
              <button
                onClick={() => submitEdit(entry.id)}
                className="px-3 py-1 bg-[var(--color-primary)] text-white rounded hover:bg-[var(--color-primary)]/80 disabled:opacity-50"
              >
                Save
              </button>
            </div>
          </div>
        ) : (
          <>
            {entry.title && (
              <h3 className="text-base font-bold text-[var(--color-text)] mb-2">
                <AuthoredText
                  text={entry.title}
                  authorship={entry.authorship}
                  field="title"
                  fallback="a"
                />
              </h3>
            )}
            <div className="content-text text-[var(--color-text)] whitespace-pre-wrap">
              <AuthoredText
                text={entry.content}
                authorship={entry.authorship}
                field="content"
                fallback={journalContentFallback(entry)}
              />
            </div>
            {entry.rawContent && (
              <details className="mt-3">
                <summary className="text-xs text-[var(--color-text-muted)] cursor-pointer select-none hover:text-[var(--color-text)] transition-colors">
                  Original transcription
                </summary>
                <div className="mt-2 px-3 py-2 bg-white/5 rounded text-sm whitespace-pre-wrap italic">
                  <AuthoredText
                    text={entry.rawContent}
                    authorship={entry.authorship}
                    field="rawContent"
                    fallback="u"
                  />
                </div>
              </details>
            )}
            {/* Readable outside edit mode too — playing a recording back
                shouldn't require putting the entry into an editable state. */}
            <JournalAttachments
              entryId={entry.id}
              attachments={entry.attachments}
              editable={false}
            />
          </>
        )}

        {((entry.ficRefs?.length ?? 0) > 0 ||
          !!entry.ideaId ||
          entryMap !== null ||
          entry.curatedTags?.length > 0 ||
          aiTags.length > 0) && (
          <div className="tag-row flex flex-wrap gap-1.5 mt-2">
            {/* Where the entry was written, when its composer was asked. Its
                photos each carry the same coordinates (they inherited them),
                so showing it once on the entry says it without repeating it
                under every picture. */}
            {entryMap && (
              <a
                href={entryMap}
                target="_blank"
                rel="noreferrer"
                onClick={e => e.stopPropagation()}
                className="px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] bg-white/5 hover:text-[var(--color-text)] transition-colors"
              >
                🗺️ map
              </a>
            )}
            {/* Only ever set on an entry dictated from the Ideas tab, and only
                while that idea still exists — the server drops the id with the
                idea, so a deleted idea leaves the entry and its recording
                behind with nothing to click. */}
            {entry.ideaId && (
              <button
                key={`i:${entry.ideaId}`}
                onClick={() => onOpenIdea?.({ ideaId: entry.ideaId! })}
                title="Open the idea this was recorded as"
                className="px-2 py-0.5 text-xs rounded border border-[var(--color-accent)]/40 text-[var(--color-accent)] bg-[var(--color-accent)]/10 hover:bg-[var(--color-accent)]/20 transition-colors"
              >
                💡 {entry.ideaTitle || 'Untitled idea'}
              </button>
            )}
            {entry.ficRefs?.map(ref => (
              <button
                key={`f:${ref.ficId}:${ref.chapterId ?? ''}`}
                onClick={() =>
                  onOpenFic?.({
                    ficId: ref.ficId,
                    chapterId: ref.chapterId ?? undefined,
                  })
                }
                title="Open in reader"
                className="px-2 py-0.5 text-xs rounded border border-[var(--color-accent)]/40 text-[var(--color-accent)] bg-[var(--color-accent)]/10 hover:bg-[var(--color-accent)]/20 transition-colors"
              >
                📖 {ref.ficTitle}
                {ref.chapterTitle ? ` · ${ref.chapterTitle}` : ''}
              </button>
            ))}
            {entry.curatedTags?.map((tag: string) => (
              <span
                key={`c:${tag}`}
                className="px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] bg-white/5"
              >
                #{tag}
              </span>
            ))}
            {aiTags.map(tag => (
              <span
                key={tag}
                className="px-2 py-0.5 text-xs rounded border border-[var(--color-primary)]/40 text-[var(--color-primary)] bg-[var(--color-primary)]/10"
              >
                {tag}
              </span>
            ))}
          </div>
        )}
      </div>
    );
  };

  return (
    <div className="flex-1 flex flex-col p-4 overflow-hidden">
      <div className="flex items-center justify-end mb-4">
        <div className="flex gap-2">
          <button
            onClick={() => setShowDelete(!showDelete)}
            title={showDelete ? 'Hide delete buttons' : 'Show delete buttons'}
            className={`px-4 py-2 border rounded-lg transition-colors ${
              showDelete
                ? 'border-red-400/50 text-red-400 bg-red-500/10'
                : 'border-white/20 text-[var(--color-text-muted)] hover:bg-white/10'
            }`}
          >
            🗑
          </button>
          <button
            onClick={() => setShowWatched(!showWatched)}
            title="Videos from your YouTube watch history"
            aria-pressed={showWatched}
            className={`px-4 py-2 border rounded-lg transition-colors ${
              showWatched
                ? 'border-[var(--color-primary)] text-[var(--color-primary)] bg-[var(--color-primary)]/10'
                : 'border-white/20 text-[var(--color-text-muted)] hover:bg-white/10'
            }`}
          >
            ▶ Watched
          </button>
          <button
            onClick={() => setShowNewEntry(!showNewEntry)}
            className="px-4 py-2 bg-[var(--color-primary)] text-white rounded-lg hover:bg-[var(--color-primary)]/80 transition-colors"
          >
            + New Entry
          </button>
        </div>
      </div>

      <div className="mb-4">
        <input
          type="text"
          value={searchInput}
          onChange={e => {
            setSearchInput(e.target.value);
            setSelectedCuratedTagId(null);
          }}
          placeholder="Search entries..."
          className="w-full bg-[var(--color-surface)] border border-white/10 rounded-lg px-4 py-2 text-[var(--color-text)] placeholder:text-[var(--color-text-muted)] focus:outline-none focus:border-[var(--color-primary)]"
        />
        <div className="tag-row flex flex-wrap gap-1.5 mt-2">
          {curatedTags?.map(tag => (
            <TagPill
              key={tag.id}
              active={selectedCuratedTagId === tag.id}
              onClick={() =>
                setSelectedCuratedTagId(
                  selectedCuratedTagId === tag.id ? null : tag.id
                )
              }
              prefix="#"
              label={tag.name}
              count={tag.entryCount > 0 ? tag.entryCount : undefined}
            />
          ))}
          <TagPill
            active={showTranscriptions}
            onClick={() => setShowTranscriptions(!showTranscriptions)}
            label="Show transcriptions"
          />
        </div>
      </div>

      {stagedUploadError && (
        <div className="mb-4 px-3 py-2 bg-red-500/10 border border-red-500/20 rounded text-sm text-red-400 flex items-center gap-2">
          {/* The message carries its own context — this banner covers both a
              rejected paste (before saving) and a failed upload (after). */}
          <span>{stagedUploadError}</span>
          <button
            onClick={() => setStagedUploadError(null)}
            className="ml-auto text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
          >
            Dismiss
          </button>
        </div>
      )}

      {voiceDrafts && voiceDrafts.length > 0 && (
        <VoiceDraftsPanel drafts={voiceDrafts} />
      )}

      {showWatched && (
        <WatchedVideos
          onJournal={video => {
            queueJournalLink(video.url);
            setShowNewEntry(true);
            setShowWatched(false);
          }}
        />
      )}

      {showNewEntry && (
        <NewEntryComposer
          onSubmit={submitNewEntry}
          onCancel={() => setShowNewEntry(false)}
        />
      )}

      <div
        ref={feedScrollRef}
        className="flex-1 overflow-y-auto overflow-x-hidden px-2 space-y-4"
      >
        {isLoading && <LoadingState />}

        {feedItems.map((item, i) => {
          // Already rendered inside its event group's wrapper below.
          if (indexInSpan.has(i) && !spanByStartIndex.has(i)) return null;

          const span = spanByStartIndex.get(i);
          if (span) {
            const categories = parseCategoryTags(span.event.categoryTags);
            return (
              <div
                key={`event-group:${span.event.id}`}
                className="rounded-lg p-1.5"
                style={{ boxShadow: categoryRingBoxShadow(categories) }}
              >
                <div className="px-1 mb-1 flex items-baseline justify-between gap-2 text-xs text-[var(--color-text-muted)]">
                  <span className="font-medium text-[var(--color-text)]">
                    <AuthoredText
                      text={span.event.title}
                      authorship={span.event.authorship}
                      field="title"
                      fallback="u"
                    />
                  </span>
                  {eventTimeLabel(span.event) && (
                    <span>{eventTimeLabel(span.event)}</span>
                  )}
                </div>
                {span.event.description && (
                  <div className="px-1 pb-1.5 text-sm text-[var(--color-text)] whitespace-pre-wrap">
                    <AuthoredText
                      text={span.event.description}
                      authorship={span.event.authorship}
                      field="description"
                      fallback="u"
                    />
                  </div>
                )}
                <div className="space-y-2">
                  {feedItems
                    .slice(span.startIndex, span.endIndex + 1)
                    .map(renderFeedItem)}
                </div>
              </div>
            );
          }

          return renderFeedItem(item);
        })}

        {entries?.length === 0 && !isLoading && (
          <div className="text-center text-[var(--color-text-muted)] py-12">
            {searchQuery
              ? 'No entries found'
              : 'No journal entries yet. Start writing!'}
          </div>
        )}

        {!isSearching && <div ref={loadMoreRef} className="h-px" aria-hidden />}
        {isFetchingNextPage && (
          <div className="text-center text-sm text-[var(--color-text-muted)] py-3">
            Loading more…
          </div>
        )}
      </div>

      {readingIssue && (
        <Suspense fallback={null}>
          <NewspaperReader
            issue={readingIssue}
            onClose={() => {
              setReadingIssue(null);
              // The card's marked-page count — and its strip of page
              // pictures — are now stale by exactly the marks just made.
              void queryClient.invalidateQueries({
                queryKey: ['newspapers', 'journal'],
              });
            }}
          />
        </Suspense>
      )}
    </div>
  );
}

/**
 * The new-entry compose box.
 *
 * Its own component for one reason: **the draft text must not be state on
 * `Journal`.** It was, and so every keystroke re-ran the whole `Journal` body
 * and re-rendered the entire feed — rebuilding the merged feed, recomputing
 * event-group spans (O(events × feed), with a `new Date` per item), re-parsing
 * every entry's tags, and constructing a fresh `Intl.DateTimeFormat` per row.
 * On a desktop that was invisible. On the iPhone typing was unusable.
 *
 * Nothing here is passed down from the feed, so lifting it out costs nothing
 * and the composer now re-renders alone.
 */
function NewEntryComposer({
  onSubmit,
  onCancel,
}: {
  onSubmit: (
    id: string,
    content: string,
    files: StagedFile[],
    clipCount: number,
    links: string[]
  ) => void;
  onCancel: () => void;
}) {
  const [content, setContent] = useDraftState('journal:new:content', '');
  // Files picked, pasted, dropped or recorded here, held until the entry they
  // belong to exists server-side.
  const [files, setFiles] = useState<StagedFile[]>([]);
  // YouTube links pasted into the composer, attached once the entry exists.
  // Staged rather than posted immediately for the same reason files are: the
  // entry they hang off is not there yet.
  const [links, setLinks] = useState<string[]>([]);
  // Videos chosen from the watch-history list arrive through the inbox: now if
  // the composer is already open, or at mount if choosing one is what opened it.
  useEffect(() => {
    const take = () => {
      const incoming = takeQueuedJournalLinks();
      if (incoming.length)
        setLinks(current => [
          ...current,
          ...incoming.filter(url => !current.includes(url)),
        ]);
    };
    take();
    return subscribeQueuedJournalLinks(take);
  }, []);
  const [error, setError] = useState<string | null>(null);
  const [recorderNotice, setRecorderNotice] = useState('');

  // The composer's Record button. Stopping stages the clip and nothing else —
  // the entry's id is minted at the first chunk, so every clip in this session
  // lands on the same entry and the server transcribes them into it in order.
  //
  // It used to fetch the transcript in the browser first, blocking on
  // `POST /api/transcribe` before the clip was even staged, because the entry
  // did not exist yet and there was nowhere server-side for the text to go.
  // Minting the id up front is what removed that constraint.
  const clips = useClipStage({ kind: 'journal' });

  const stage = (transfer: DataTransfer | null, e: React.SyntheticEvent) => {
    const { accepted, rejected } = filesFromTransfer(transfer);
    if (accepted.length === 0) {
      // A paste carrying files we can't take says so; one carrying no files at
      // all is ordinary text and still belongs to the textarea.
      setError(rejectedFilesMessage(rejected));
      return;
    }
    e.preventDefault();
    setError(null);
    setFiles(current => [...current, ...accepted.map(file => ({ file }))]);
  };

  const submit = () => {
    // A photo with no words is a real entry — and the one that most needs its
    // title generated from a caption. So is a recording with no words typed.
    // So is a video someone watched and has not written about yet.
    if (
      !content.trim() &&
      files.length === 0 &&
      links.length === 0 &&
      clips.clips.length === 0
    )
      return;
    onSubmit(clips.claimId(), content, files, clips.clips.length, links);
    // Not awaited: the clips are on the device, and the queue lands them behind
    // the create in JOURNAL_LANE whenever the backend is next reachable.
    void clips.commit();
    setContent('');
    setFiles([]);
    setLinks([]);
    clips.reset();
  };

  return (
    <div
      className="mb-4 p-4 bg-[var(--color-surface)] rounded-lg border border-white/10"
      // The entry does not exist server-side yet, so a file pasted here is
      // held until the create succeeds and uploaded then.
      onPaste={e => stage(e.clipboardData, e)}
      onDrop={e => stage(e.dataTransfer, e)}
      onDragOver={e => {
        if (e.dataTransfer?.types?.includes('Files')) e.preventDefault();
      }}
    >
      <textarea
        value={content}
        onChange={e => setContent(e.target.value)}
        autoFocus
        onKeyDown={e => {
          if (e.key === 'Escape') {
            setContent('');
            onCancel();
            return;
          }
          // Enter saves; Shift+Enter inserts a newline.
          if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            submit();
          }
        }}
        placeholder="Write your journal entry..."
        rows={4}
        className="w-full bg-transparent text-[var(--color-text)] placeholder:text-[var(--color-text-muted)] resize-none focus:outline-none"
      />
      <AttachmentButtons
        idPrefix="journal-new-entry"
        onFiles={picked => {
          setError(null);
          setFiles(current => [...current, ...picked.map(file => ({ file }))]);
        }}
        onLink={url => {
          setError(null);
          setLinks(current => [...current, url]);
        }}
        extra={
          <RecordingButton
            status={clips.status}
            starting={clips.starting}
            onClick={clips.toggle}

            title="Record — the clip is attached to the entry and transcribed into it after you save"
            testId="journal-new-entry-transcribe"
          />
        }
      />
      <ClipStrip stage={clips} testId="journal-new-entry" />
      {error && (
        <div className="mt-2 px-3 py-2 bg-red-500/10 border border-red-500/20 rounded text-sm text-red-400">
          {error}
        </div>
      )}
      {files.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mt-2">
          {files.map((s, i) => (
            <span
              key={`${s.file.name}:${i}`}
              className="flex items-center gap-1 px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] bg-white/5"
            >
              {s.file.name || 'attachment'}
              <button
                onClick={() =>
                  setFiles(current => current.filter((_, index) => index !== i))
                }
                aria-label={`Remove ${s.file.name || 'attachment'}`}
                className="text-red-400 hover:text-red-300"
              >
                ×
              </button>
            </span>
          ))}
          <span className="text-xs text-[var(--color-text-muted)] self-center">
            attached on save
          </span>
        </div>
      )}
      {links.length > 0 && (
        <div className="flex flex-wrap gap-1.5 mt-2">
          {links.map((url, i) => (
            <span
              key={`${url}:${i}`}
              className="flex items-center gap-1 px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] bg-white/5"
              data-testid="journal-new-entry-staged-link"
            >
              <span className="truncate max-w-[16rem]">▶️ {url}</span>
              <button
                onClick={() =>
                  setLinks(current => current.filter((_, index) => index !== i))
                }
                aria-label={`Remove ${url}`}
                className="text-red-400 hover:text-red-300"
              >
                ×
              </button>
            </span>
          ))}
          <span className="text-xs text-[var(--color-text-muted)] self-center">
            downloaded after save
          </span>
        </div>
      )}
      <div className="flex items-center justify-end gap-2 mt-2">
        <div className="flex-1" />
        <button
          onClick={() => {
            // Cancelling discards the staged clips too — the entry they were
            // recorded for is being abandoned, and unlike edit mode there is no
            // existing row for them to belong to.
            for (const clip of clips.clips) clips.remove(clip.id);
            clips.reset();
            setFiles([]);
            setLinks([]);
            setContent('');
            onCancel();
          }}
          className="px-3 py-1 text-[var(--color-text-muted)] hover:text-[var(--color-text)]"
        >
          Cancel
        </button>
        <button
          onClick={submit}
          disabled={
            !content.trim() &&
            files.length === 0 &&
            links.length === 0 &&
            clips.clips.length === 0
          }
          className="px-3 py-1 bg-[var(--color-primary)] text-white rounded hover:bg-[var(--color-primary)]/80 disabled:opacity-50"
        >
          Save
        </button>
      </div>
    </div>
  );
}

// Shown in edit mode for an entry that's nothing but a single recording
// (isVoiceOnlyEntry): offers to fold that recording into another entry from
// the same day instead of the recording living as its own bare entry. Only
// entries from the same local day are candidates — the backend enforces this
// too (backend/routes/journal.py's merge route), this just keeps the picker
// from offering something the server would reject.
function MergeIntoPicker({
  entry,
  onMerged,
}: {
  entry: JournalEntry;
  onMerged: () => void;
}) {
  const queryClient = useQueryClient();
  const [targetId, setTargetId] = useState('');

  const {
    data: candidates,
    isLoading,
    isError,
    error: candidatesError,
  } = useQuery({
    queryKey: ['journal', 'mergeCandidates', entry.id],
    queryFn: () => api.journal.mergeCandidates(entry.id),
  });

  const merge = useMutation({
    mutationFn: (targetId: string) => api.journal.merge(entry.id, targetId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['journal'] });
      onMerged();
    },
  });

  if (isLoading) return null;

  // Surfaced rather than swallowed: a request that 404s (e.g. a backend that
  // hasn't picked up this route yet) used to look identical to "no other
  // entries today" — silence either way — which made the feature look absent
  // instead of broken.
  if (isError) {
    return (
      <ErrorBanner
        error={`Couldn't check for other entries to merge into: ${(candidatesError as Error).message}`}
      />
    );
  }

  if (!candidates || candidates.length === 0) return null;

  return (
    <div className="mt-3 p-2 rounded border border-white/10 bg-white/5">
      <div className="text-xs text-[var(--color-text-muted)] mb-1.5">
        Just a recording — attach it to another entry from today instead?
      </div>
      <div className="flex items-center gap-2">
        <select
          value={targetId}
          onChange={e => setTargetId(e.target.value)}
          aria-label="Entry to merge into"
          className="flex-1 min-w-0 bg-[var(--color-surface)] border border-white/10 rounded px-2 py-1 text-sm text-[var(--color-text)]"
        >
          <option value="">Choose an entry…</option>
          {candidates.map(c => (
            <option key={c.id} value={c.id}>
              {(c.title || c.content || '(untitled)').slice(0, 60)}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => targetId && merge.mutate(targetId)}
          disabled={!targetId || merge.isPending}
          className="shrink-0 px-2 py-1 text-xs rounded border border-white/10 text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:border-white/20 disabled:opacity-50"
        >
          {merge.isPending ? 'Merging…' : 'Merge'}
        </button>
      </div>
      {merge.isError && (
        <div className="mt-1.5 text-xs text-red-400">
          {(merge.error as Error).message}
        </div>
      )}
    </div>
  );
}

// Clips from the STT listener's Journal hotkey that haven't resolved into an
// entry yet — still being cross-checked by several local STT models, or
// stuck in error. Open by default: this is meant to be noticed, not dug for.
function VoiceDraftsPanel({ drafts }: { drafts: JournalVoiceDraft[] }) {
  const queryClient = useQueryClient();
  const invalidate = () =>
    queryClient.invalidateQueries({ queryKey: ['journal', 'voiceDrafts'] });

  const retryDraft = useMutation({
    mutationFn: (id: string) => api.journal.voiceDrafts.retry(id),
    onSuccess: invalidate,
  });
  const deleteDraft = useMutation({
    mutationFn: (id: string) => api.journal.voiceDrafts.delete(id),
    onSuccess: invalidate,
  });

  const processingCount = drafts.filter(d => d.status === 'processing').length;
  const errorCount = drafts.filter(d => d.status === 'error').length;

  return (
    <details
      open
      className="mb-4 p-3 bg-[var(--color-surface)] rounded-lg border border-white/10"
    >
      <summary className="text-sm text-[var(--color-text-muted)] cursor-pointer select-none hover:text-[var(--color-text)] transition-colors">
        🎙 Voice drafts
        {processingCount > 0 && ` · ${processingCount} processing`}
        {errorCount > 0 && ` · ${errorCount} failed`}
      </summary>
      <div className="mt-2 flex flex-col gap-2">
        {drafts.map(d => (
          <div key={d.id} className="flex items-center gap-2">
            {/* eslint-disable-next-line jsx-a11y/media-has-caption */}
            <audio src={d.url} controls className="h-8 flex-1 min-w-0" />
            {d.status === 'processing' && (
              <span className="text-xs text-[var(--color-text-muted)] whitespace-nowrap">
                Processing…
              </span>
            )}
            {d.status === 'error' && (
              <>
                <span
                  className="text-xs text-red-400 truncate max-w-[16rem]"
                  title={d.error ?? undefined}
                >
                  {d.error || 'Failed'}
                </span>
                <button
                  onClick={() => retryDraft.mutate(d.id)}
                  disabled={retryDraft.isPending}
                  className="px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] hover:text-[var(--color-text)] hover:border-white/40 transition-colors disabled:opacity-50"
                >
                  Retry
                </button>
                <button
                  onClick={() => deleteDraft.mutate(d.id)}
                  disabled={deleteDraft.isPending}
                  className="px-2 py-0.5 text-xs rounded border border-white/20 text-[var(--color-text-muted)] hover:text-red-400 hover:border-red-400/40 transition-colors disabled:opacity-50"
                >
                  Discard
                </button>
              </>
            )}
          </div>
        ))}
      </div>
    </details>
  );
}

// `duplicate` is legacy: briefings written before linking existed can still
// carry it. `pending` covers an item that was never resolved before the
// accept/reject card retired — there is no backend left to act on it, so it
// just shows as still-open history.
const PROPOSED_TODO_STATUS_LABEL: Record<string, string> = {
  pending: 'Not resolved',
  done: 'Done',
  accepted: 'Added to to-dos',
  rejected: 'Dismissed',
  duplicate: 'Already on your list — skipped',
};

// A frozen, read-only rendering of a past briefing's plan for the day. The
// accept/reject card (BriefingTodos.tsx) that used to sit here is retired —
// the briefing now writes straight into the Chat tab's to-do bar with no
// confirm step — but the day's plan is still the record of what actually got
// done, so old messages' resolved status is kept visible rather than dropped.
function ProposedTodoHistory({ items }: { items: ProposedTodo[] }) {
  return (
    <div className="mt-2 space-y-1 rounded-lg border border-white/10 bg-[var(--color-surface)]/60 p-2">
      {items.map(p => (
        <div
          key={p.id}
          className="flex items-baseline justify-between gap-2 px-1 py-0.5"
        >
          <span
            className={`text-sm ${p.status === 'rejected' ? 'text-[var(--color-text-muted)] line-through' : 'text-[var(--color-text)]'}`}
          >
            {p.title}
          </span>
          <span className="text-xs text-[var(--color-text-muted)] shrink-0">
            {PROPOSED_TODO_STATUS_LABEL[p.status] ?? p.status}
            {p.resolvedAt &&
              ` · ${formatCompletedAt(new Date(p.resolvedAt * 1000).toISOString())}`}
          </span>
        </div>
      ))}
    </div>
  );
}

// A saved chat day in the journal feed: collapsed by default (chats get long),
// dimmed like transcriptions, with its full transcript lazily fetched on expand.
// memo'd, like the two feed items below it. These render once per row in an
// unbounded feed and none of them depends on anything the composer or the
// search box changes; without memo they all re-rendered whenever Journal did.
// SavedChatItem is the expensive one — an expanded chat re-runs react-markdown
// over every message in it.
const SavedChatItem = memo(function SavedChatItem({
  conversation,
}: {
  conversation: DatedConversation;
}) {
  const [open, setOpen] = useState(false);
  const lightbox = useLightbox();
  const { data, isLoading } = useQuery({
    queryKey: ['chat', 'conversation', conversation.id],
    queryFn: () => api.chat.getConversation(conversation.id),
    enabled: open,
  });

  const dayLabel = formatDay(conversation.dayKey + 'T00:00:00');
  const isWebSearch = conversation.mode === 'websearch';
  const title =
    conversation.title ||
    `${isWebSearch ? 'Web search' : 'Chat'} — ${dayLabel}`;
  const messages = data?.messages ?? [];

  return (
    <details
      className="p-3 bg-[var(--color-surface)]/50 rounded-lg border border-white/5 opacity-70"
      onToggle={e => setOpen((e.target as HTMLDetailsElement).open)}
    >
      <summary className="cursor-pointer select-none list-none flex items-baseline justify-between gap-2">
        <span className="text-[var(--color-text)] truncate">
          {isWebSearch ? '🔎' : '💬'} {title}
        </span>
        <span className="text-xs text-[var(--color-text-muted)] shrink-0">
          {dayLabel} · {conversation.messageCount} msg
          {conversation.messageCount === 1 ? '' : 's'}
        </span>
      </summary>
      <div className="mt-3 space-y-2">
        {isLoading && (
          <div className="text-sm text-[var(--color-text-muted)]">Loading…</div>
        )}
        {messages.map(m => {
          if (m.role === 'system') {
            if (!isBreak(m)) return null;
            return (
              <div
                key={m.id}
                className="text-[10px] uppercase tracking-wide text-[var(--color-text-muted)] text-center py-1"
              >
                New chat
              </div>
            );
          }
          // The day's plan is the record of what actually got done, so it has
          // to survive the chat-day rollover into the feed's history.
          const proposedTodos = parseProposedTodos(m.metadata);
          // What was spoken and what was photographed are part of the day as
          // much as the words are, and this card is the only place a past chat
          // can be read — ChatPanel only ever shows the current chat day.
          // Same split as there: clips are an <audio> bar, pictures a strip.
          const photos = photoAttachments(m.attachments);
          const clips = clipAttachments(m.attachments);
          return (
            <div
              key={m.id}
              className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              <div
                className={`content-text max-w-[85%] rounded-lg px-3 py-1.5 text-sm ${m.role === 'user' ? 'bg-[var(--color-primary)]/80 text-white' : 'bg-white/5 text-[var(--color-text)]'}`}
              >
                {photos.length > 0 && (
                  <div className="mb-2 flex flex-wrap gap-2">
                    {photos.map(attachment => (
                      <button
                        key={attachment.id}
                        type="button"
                        onClick={() => lightbox.open(attachment.url)}
                      >
                        <img
                          src={attachment.url}
                          // The reading is the alt text for ChatPanel's
                          // reason: it is the only thing the model ever saw
                          // of this picture.
                          alt={attachment.description || 'Attached photo'}
                          className="max-h-32 rounded"
                        />
                      </button>
                    ))}
                  </div>
                )}
                <ChatClips clips={clips} />
                {m.content.trim().length > 0 &&
                  (m.role === 'user' ? (
                    <div className="whitespace-pre-wrap">{m.content}</div>
                  ) : (
                    <MessageMarkdown content={m.content} />
                  ))}
                {proposedTodos.length > 0 && (
                  <ProposedTodoHistory items={proposedTodos} />
                )}
              </div>
            </div>
          );
        })}
      </div>
      <ImageLightbox src={lightbox.src} onClose={lightbox.close} />
    </details>
  );
});

// An archived paper (drawings) in the journal feed: a header with the day and a
// horizontal filmstrip of page thumbnails. Tapping a page opens it full-screen.
// View-only here — the paper is a record of what was drawn that day.
const JournalPaperItem = memo(function JournalPaperItem({
  paper,
}: {
  paper: JournalPaper;
}) {
  const lightbox = useLightbox();

  const dayLabel = formatDay(paper.journalDate + 'T00:00:00');
  const title = paper.title || `Drawings — ${dayLabel}`;
  const pages = paper.pages.filter(pg => pg.imageUrl);

  return (
    <ItemCard
      title={
        <span className="text-[var(--color-text)] truncate">🖊 {title}</span>
      }
      meta={
        <span className="text-xs text-[var(--color-text-muted)] shrink-0">
          {dayLabel} · {paper.pages.length} page
          {paper.pages.length === 1 ? '' : 's'}
        </span>
      }
      body={
        <>
          <PageFilmstrip
            pages={pages}
            lightbox={lightbox}
            emptyLabel="No pages"
          />
          <ImageLightbox src={lightbox.src} onClose={lightbox.close} whiteBg />
        </>
      }
    />
  );
});

/** The row of page thumbnails a paper shows in the feed.
 *
 * Shared by the paper card and the study card rather than copied into the
 * second one: they show the same thing, and a copy is how two views of one
 * object drift apart. */
function PageFilmstrip({
  pages,
  lightbox,
  emptyLabel,
}: {
  pages: { id: string; imageUrl: string | null }[];
  lightbox: ReturnType<typeof useLightbox>;
  emptyLabel: string | null;
}) {
  if (pages.length === 0) {
    return emptyLabel ? (
      <div className="flex gap-2 pb-1">
        <span className="text-sm text-[var(--color-text-muted)] italic">
          {emptyLabel}
        </span>
      </div>
    ) : null;
  }
  return (
    <div className="flex gap-2 overflow-x-auto pb-1">
      {pages.map(pg => (
        <button
          key={pg.id}
          onClick={() => lightbox.open(pg.imageUrl)}
          className="shrink-0 h-32 rounded-md overflow-hidden border border-white/10 bg-white hover:border-[var(--color-primary)] transition-colors"
          title="View"
        >
          {/* Fixed height, width follows the page — a landscape page used to
              be cropped to its top-left corner. Lazy because a newspaper issue
              can put forty of these in one horizontally scrolling strip. */}
          <img
            src={pg.imageUrl!}
            alt=""
            loading="lazy"
            className="h-full w-auto object-contain"
          />
        </button>
      ))}
    </div>
  );
}

const STUDY_KIND_ICON: Record<JournalStudySource['kind'], string> = {
  pdf: '📕',
  web: '🌐',
  youtube: '🎬',
};

/** A study source filed into the Journal: the media, the pages and the note.
 *
 * All three together because they are one sitting — reading the article and
 * writing the page beside it are not two events in the day's record. The media
 * is a heading and a link rather than a thumbnail: yt-dlp saves no poster, and
 * an archived page renders in a sandboxed iframe whose contents cannot be
 * screenshotted from outside it. */
const JournalStudyItem = memo(function JournalStudyItem({
  study,
}: {
  study: JournalStudySource;
}) {
  const lightbox = useLightbox();

  const dayLabel = formatDay(study.journalDate + 'T00:00:00');
  const pages = study.pages.filter(pg => pg.imageUrl);
  const unavailable = study.fileAvailable === false;

  return (
    <ItemCard
      title={
        <span className="text-[var(--color-text)] truncate">
          {STUDY_KIND_ICON[study.kind]} {study.title || 'Untitled'}
        </span>
      }
      meta={
        <span className="text-xs text-[var(--color-text-muted)] shrink-0">
          {dayLabel}
        </span>
      }
      body={
        <>
          {study.sourceUrl && (
            <a
              href={study.sourceUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="block truncate text-xs text-[var(--color-text-muted)] hover:underline mb-2"
            >
              {study.sourceUrl}
            </a>
          )}
          {unavailable && (
            <div className="text-xs text-amber-400 mb-2">
              {study.fileUnavailableReason}
            </div>
          )}

          {/* No empty label: a source studied entirely in the Notebook half
              never had a paper, and "No pages" would read as something
              missing. */}
          <PageFilmstrip pages={pages} lightbox={lightbox} emptyLabel={null} />

          {study.note && (
            <div
              className={
                pages.length > 0 ? 'mt-2 pt-2 border-t border-white/10' : 'mt-1'
              }
            >
              <p className="text-sm text-[var(--color-text)] whitespace-pre-wrap break-words">
                {study.note}
                {study.noteTruncated && (
                  <span className="text-[var(--color-text-muted)] italic">
                    {' '}
                    … (note truncated)
                  </span>
                )}
              </p>
            </div>
          )}

          <ImageLightbox src={lightbox.src} onClose={lightbox.close} whiteBg />
        </>
      }
    />
  );
});

// An archived newspaper issue in the journal feed: the day's paper, the pages
// written on, and a way back into the reader. Every archived issue gets one,
// marked or not — the feed is the record of the day, and "the paper arrived and
// I never opened it" is part of that record.
//
// The pages are shown the way a journal photo is: a small strip, blown up by
// the same ImageLightbox the paper and study cards use. Only the header opens
// the reader — the card cannot be one big button any more, because the strip is
// made of buttons and nesting those is invalid HTML React will not stop you
// writing.
const JournalNewspaperItem = memo(function JournalNewspaperItem({
  newspaper,
  onOpen,
}: {
  newspaper: JournalNewspaper;
  onOpen: () => void;
}) {
  const lightbox = useLightbox();
  const dayLabel = formatDay(newspaper.date + 'T00:00:00');
  const marked = newspaper.markedPages;
  // Defaulted, not read straight through: the persisted cache is restored
  // before any refetch and can be 30 days old, so this renders against rows
  // written by an earlier version of the app. `pages` arrived after those rows
  // did, and mapping over the missing key threw during render — which, with no
  // error boundary, took the whole app down rather than one card's thumbnails.
  // Bumping PERSIST_BUSTER discards those rows; this makes the next such
  // addition cost a strip instead of a white screen.
  const pages = (newspaper.pages ?? []).map(pg => ({
    id: String(pg.page),
    imageUrl: pg.imageUrl,
  }));
  return (
    <ItemCard
      title={
        <button
          onClick={onOpen}
          className={`w-full text-left hover:text-[var(--color-primary)] transition-colors${
            pages.length > 0 ? ' mb-2' : ''
          }`}
        >
          <div className="flex items-baseline justify-between gap-2">
            <span className="text-[var(--color-text)] truncate">
              📰 Toronto Star — {dayLabel}
            </span>
            <span className="text-xs text-[var(--color-text-muted)] shrink-0">
              {marked
                ? `${marked} of ${newspaper.pageCount} page${
                    newspaper.pageCount === 1 ? '' : 's'
                  } marked up`
                : `${newspaper.pageCount} page${
                    newspaper.pageCount === 1 ? '' : 's'
                  } · not marked up`}
            </span>
          </div>
        </button>
      }
      body={
        <>
          {/* No empty label: an issue nobody has opened has no pictures yet,
              and "No pages" would read as something missing when the paper is
              right there behind the header. */}
          <PageFilmstrip pages={pages} lightbox={lightbox} emptyLabel={null} />
          <ImageLightbox src={lightbox.src} onClose={lightbox.close} whiteBg />
        </>
      }
    />
  );
});

// A day's map in the journal feed: where the phone went, with an orange pin
// wherever an entry was written. The picture is drawn server-side on first view
// and its URL changes whenever the day does, so a card for today stays current
// without anything here having to know. Non-selectable, like the other
// derived cards.
const JournalTimelapseItem = memo(function JournalTimelapseItem({
  timelapse,
}: {
  timelapse: JournalTimelapse;
}) {
  const label = new Date(`${timelapse.month}-01T12:00:00`).toLocaleDateString(
    undefined,
    { month: 'long', year: 'numeric' }
  );
  return (
    <ItemCard
      title={
        <div className="mb-2 text-[var(--color-text)] truncate">
          🎞️ Where you went — {label}
        </div>
      }
      body={
        <video
          className="w-full rounded-md max-h-96 bg-black"
          src={timelapse.videoUrl}
          poster={timelapse.posterUrl}
          controls
          playsInline
          preload="none"
          aria-label={`Timelapse of ${label}`}
        />
      }
    />
  );
});

const JournalLocationItem = memo(function JournalLocationItem({
  day,
}: {
  day: JournalLocationDay;
}) {
  const lightbox = useLightbox();
  const dayLabel = formatDay(day.date + 'T00:00:00');
  const spent = whereaboutsLine(day.whereabouts);
  const summary = daySummary(day);
  return (
    <ItemCard
      title={
        <div className="flex items-baseline justify-between gap-2 mb-2">
          <span className="text-[var(--color-text)] truncate">
            🗺️ Where you went — {dayLabel}
          </span>
          {summary && (
            <span className="text-xs text-[var(--color-text-muted)] shrink-0">
              {summary}
            </span>
          )}
        </div>
      }
      body={
        <>
          {spent && (
            <p className="text-sm text-[var(--color-text-muted)] mb-2">
              {spent}
            </p>
          )}
          {day.commutes?.map((trip, i) => (
            <p key={i} className="text-xs text-[var(--color-text-muted)] mb-1">
              {commuteLine(trip)}
            </p>
          ))}
          <button
            type="button"
            className="block w-full"
            onClick={() => lightbox.open(day.imageUrl)}
          >
            <img
              src={day.imageUrl}
              alt={`Map of where you went on ${dayLabel}`}
              loading="lazy"
              className="w-full max-h-72 object-cover rounded-md"
            />
          </button>
          <ImageLightbox src={lightbox.src} onClose={lightbox.close} />
        </>
      }
    />
  );
});

const TASK_LIST_LABELS: Record<string, string> = {
  todo: 'To-Do',
  chores: 'Chores',
  archive: 'Archive',
  daily: 'Daily',
};

// A task completion/deletion in the journal feed: a small one-line notification,
// deliberately much smaller than an entry card. Non-selectable (a passive log).
// The list it came from (To-Do / Chores / Archive / Daily) is shown as a pill.
// Clicking expands it (like a to-do row) to reveal the task's saved notes.
function JournalTaskEventItem({
  event,
  formatDate,
}: {
  event: TaskEvent;
  formatDate: (date: string) => string;
}) {
  const [expanded, setExpanded] = useState(false);
  const removed = event.kind === 'task_deleted';
  const listLabel = event.taskList ? TASK_LIST_LABELS[event.taskList] : null;
  return (
    <button
      type="button"
      onClick={() => setExpanded(v => !v)}
      className="w-full text-left px-3 py-1.5 rounded hover:bg-white/5 transition-colors"
    >
      <div className="flex items-baseline gap-2 text-xs text-[var(--color-text-muted)]">
        <span
          className={
            removed ? 'text-red-400/70' : 'text-[var(--color-primary)]'
          }
        >
          {removed ? '✕' : '✓'}
        </span>
        <span className="min-w-0 truncate">
          {removed ? 'Removed' : 'Completed'}:{' '}
          <span className="text-[var(--color-text)]">{event.title}</span>
        </span>
        {listLabel && (
          <span className="shrink-0 px-1.5 py-0.5 rounded border border-white/15 text-[10px] uppercase tracking-wide opacity-80">
            {listLabel}
          </span>
        )}
        <span className="ml-auto shrink-0 opacity-70">
          {formatDate(event.createdAt)}
        </span>
      </div>
      {expanded && (
        <div className="mt-1 pl-5 text-xs text-[var(--color-text-muted)]">
          {event.detail ? (
            <span className="whitespace-pre-wrap">{event.detail}</span>
          ) : (
            <span className="italic opacity-70">No additional notes.</span>
          )}
        </div>
      )}
    </button>
  );
}

// A purchase in the journal feed. A line typed on the Daily page is one row,
// as small as a task event; a receipt or a clip gets a card with the photo and
// what was said. View-only, like a meal.
const JournalSpendingItem = memo(function JournalSpendingItem({
  entry,
}: {
  entry: SpendingEntry;
}) {
  const lightbox = useLightbox();
  const title = spendingTitle(entry);
  const amount = spendingAmountLabel(entry);
  const dayLabel = formatDayTime(entry.createdAt);

  if (isCompactSpending(entry)) {
    return (
      <div className="flex items-baseline gap-2 px-3 py-1.5 text-xs text-[var(--color-text-muted)]">
        <span aria-hidden>💳</span>
        <span className="min-w-0 truncate text-[var(--color-text)]">
          {title}
        </span>
        <span className="tabular-nums text-[var(--color-text)]">{amount}</span>
        <span className="ml-auto shrink-0 opacity-70">{dayLabel}</span>
      </div>
    );
  }

  const geoLink = mapLink(entry.latitude, entry.longitude);
  const photos = visualMedia(entry.media).filter(m => m.kind === 'image');
  return (
    <ItemCard
      title={
        <span className="text-[var(--color-text)] truncate">
          🧾 {title}
          {geoLink && (
            <a
              href={geoLink}
              target="_blank"
              rel="noreferrer"
              onClick={e => e.stopPropagation()}
              className="text-[var(--color-text-muted)] underline hover:text-[var(--color-text)]"
            >
              {' '}
              · 🗺️ map
            </a>
          )}
        </span>
      }
      meta={
        <span className="text-xs text-[var(--color-text-muted)] shrink-0">
          <span className="tabular-nums text-[var(--color-text)] mr-2">
            {amount}
          </span>
          {dayLabel}
        </span>
      }
      body={
        <>
          {entry.notes && (
            <div className="text-sm text-[var(--color-text)] whitespace-pre-wrap mb-2">
              <AuthoredText
                text={entry.notes}
                authorship={entry.authorship}
                field="notes"
                fallback="u"
              />
            </div>
          )}
          <MealClips media={entry.media} />
          {photos.length > 0 && (
            <div className="flex gap-2 overflow-x-auto pb-1">
              {photos.map(m => (
                <button
                  key={m.id}
                  onClick={() => lightbox.open(m.url)}
                  className="shrink-0 h-28 rounded-md overflow-hidden border border-white/10 hover:border-[var(--color-primary)] transition-colors"
                  title="View receipt"
                >
                  <img
                    src={m.url}
                    alt="Receipt"
                    className="h-full w-auto object-contain"
                  />
                </button>
              ))}
            </div>
          )}
          <UndoRotation collection="spending" media={photos} />
          <ImageLightbox src={lightbox.src} onClose={lightbox.close} />
        </>
      }
    />
  );
});

// A food-log entry in the journal feed: dish/place/rating with a media
// filmstrip. View-only here — editing happens in the Food tab.
const JournalFoodItem = memo(function JournalFoodItem({
  food,
}: {
  food: FoodJournalItem;
}) {
  const lightbox = useLightbox();
  const stars = ratingStars(food.rating);
  const geoLink = mapLink(food.latitude, food.longitude);

  const dayLabel = formatDayTime(food.createdAt);

  return (
    <ItemCard
      title={
        <span className="text-[var(--color-text)] truncate">
          🍽 {foodTitle(food)}
          {food.place && (
            <span className="text-[var(--color-text-muted)]">
              {' '}
              · 📍 {food.place}
            </span>
          )}
          {geoLink && (
            <a
              href={geoLink}
              target="_blank"
              rel="noreferrer"
              onClick={e => e.stopPropagation()}
              className="text-[var(--color-text-muted)] underline hover:text-[var(--color-text)]"
            >
              {' '}
              · 🗺️ map
            </a>
          )}
        </span>
      }
      meta={
        <span className="text-xs text-[var(--color-text-muted)] shrink-0">
          {stars && (
            <span className="text-[var(--color-primary)] mr-2">{stars}</span>
          )}
          {dayLabel}
        </span>
      }
      body={
        <>
          <EntryWeatherLine weather={food.weather} className="block mb-2" />
          {food.notes && (
            <div className="text-sm text-[var(--color-text)] whitespace-pre-wrap mb-2">
              <AuthoredText
                text={food.notes}
                authorship={food.authorship}
                field="notes"
                fallback="u"
              />
            </div>
          )}

          <MealClips media={food.media} />

          <UndoRotation collection="food" media={food.media} />
          {visualMedia(food.media).length > 0 && (
            <div className="flex gap-2 overflow-x-auto pb-1">
              {visualMedia(food.media).map(m =>
                m.kind === 'video' ? (
                  <video
                    key={m.id}
                    src={m.url}
                    controls
                    className="shrink-0 h-28 rounded-md border border-white/10"
                  />
                ) : (
                  <button
                    key={m.id}
                    onClick={() => lightbox.open(m.url)}
                    className="shrink-0 h-28 rounded-md overflow-hidden border border-white/10 hover:border-[var(--color-primary)] transition-colors"
                    title="View"
                  >
                    {/* Fixed height, width follows the photo — a wide meal
                        shot in a square box lost its edges. */}
                    <img
                      src={m.url}
                      alt=""
                      className="h-full w-auto object-contain"
                    />
                  </button>
                )
              )}
            </div>
          )}

          {food.recipe && (
            <div className="mt-2">
              <span className="px-2 py-0.5 text-xs rounded border border-[var(--color-primary)]/40 text-[var(--color-primary)] bg-[var(--color-primary)]/10">
                🍳 {food.recipe.title}
              </span>
            </div>
          )}

          <ImageLightbox src={lightbox.src} onClose={lightbox.close} />
        </>
      }
    />
  );
});
