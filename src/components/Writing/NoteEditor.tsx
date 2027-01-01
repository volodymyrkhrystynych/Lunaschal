import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { fieldClass } from '@/lib/authorship';
import { api } from '../../hooks/api';
import { documentKey, resetRevision } from '../../lib/writingDocuments';
import { useWritingNoteUpdate } from '../../offline/mutationDefaults';
import { DOC_TYPE_LABELS, type DocType } from './WritingNav';
import { NoteHistory } from './NoteHistory';
import { ConflictBanner } from './ConflictBanner';
import { ProseEditor } from './ProseEditor';
import { useAutosave } from './useAutosave';
import { useWritingTime } from './useWritingTime';
import { TextSizeButtons } from './TextSizeButtons';
import {
  CHAPTER_FONT_SIZE_STEP,
  getStoredChapterFontSize,
  setStoredChapterFontSize,
} from '../../lib/fontSize';
import { useShortcutScope } from '../../shortcuts/ShortcutProvider';
import { useDocumentConflict } from './useDocumentConflict';

interface Props {
  noteId: string;
}

const SAVE_DEBOUNCE_MS = 1500;

export function NoteEditor({ noteId }: Props) {
  const [content, setContent] = useState('');
  const [title, setTitle] = useState('');
  const [editingTitle, setEditingTitle] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const [saveStatus, setSaveStatus] = useState<'saved' | 'saving' | 'unsaved'>(
    'saved'
  );
  const [fontSize, setFontSize] = useState(getStoredChapterFontSize);
  const adjustFontSize = (delta: number) =>
    setFontSize(px => setStoredChapterFontSize(px + delta));
  useShortcutScope(1, {
    fontUp: () => adjustFontSize(CHAPTER_FONT_SIZE_STEP),
    fontDown: () => adjustFontSize(-CHAPTER_FONT_SIZE_STEP),
  });
  const saveStatusRef = useRef(saveStatus);
  saveStatusRef.current = saveStatus;

  const { data: note, isLoading } = useQuery({
    queryKey: ['writing', 'note', noteId],
    queryFn: () => api.writing.getNote(noteId),
    enabled: !!noteId,
  });

  // Offline-queueable: each save names the revision it was edited from, read
  // when it is sent; the registered defaults invalidate the writing caches.
  const updateNote = useWritingNoteUpdate({
    onSuccess: reply => {
      if (reply.conflict) {
        setSaveStatus('unsaved');
        conflict.refused();
      } else {
        setSaveStatus('saved');
      }
    },
    onError: () => setSaveStatus('unsaved'),
  });

  const conflict = useDocumentConflict({
    documentKey: documentKey('note', noteId),
    document: note,
    isClean: () => saveStatusRef.current === 'saved',
    load: (loaded, text) => {
      setContent(text);
      setTitle(loaded.title);
      setSaveStatus(text === loaded.content ? 'saved' : 'unsaved');
    },
    fetchLatest: () => api.writing.getNote(noteId),
    saveText: (text, baseRevision) => {
      setSaveStatus('saving');
      updateNote.mutate({ noteId, content: text, baseRevision });
    },
  });

  useWritingTime();
  const autosave = useAutosave(value => {
    setSaveStatus('saving');
    updateNote.mutate({
      noteId,
      content: value,
      baseRevision: note?.revision,
    });
  });

  const handleContentChange = (value: string) => {
    setContent(value);
    setSaveStatus('unsaved');
    if (conflict.conflict) {
      autosave.cancel();
      conflict.holdEdit(value);
      return;
    }
    autosave.schedule(value);
  };

  const handleTitleSave = () => {
    const trimmed = title.trim();
    if (!trimmed) return;
    setEditingTitle(false);
    updateNote.mutate({ noteId, title: trimmed, baseRevision: note?.revision });
  };

  if (isLoading) {
    return (
      <div className="flex-1 flex items-center justify-center text-[var(--color-text-muted)]">
        Loading…
      </div>
    );
  }

  const statusLabel =
    saveStatus === 'saved'
      ? 'Saved'
      : saveStatus === 'saving'
        ? 'Saving…'
        : 'Unsaved';
  const statusColor =
    saveStatus === 'saved'
      ? 'text-green-500'
      : saveStatus === 'saving'
        ? 'text-yellow-400'
        : 'text-[var(--color-text-muted)]';

  return (
    <div className="flex-1 flex flex-col overflow-hidden">
      <div className="flex items-center justify-between px-4 py-2 border-b border-white/10 bg-[var(--color-surface)] shrink-0 gap-3">
        {editingTitle ? (
          <input
            autoFocus
            value={title}
            onChange={e => setTitle(e.target.value)}
            onBlur={handleTitleSave}
            onKeyDown={e => {
              if (e.key === 'Enter') handleTitleSave();
              if (e.key === 'Escape') {
                setTitle(note?.title ?? '');
                setEditingTitle(false);
              }
            }}
            className="flex-1 bg-transparent text-sm font-medium text-[var(--color-text)] border-b border-[var(--color-primary)] focus:outline-none"
          />
        ) : (
          <button
            onClick={() => setEditingTitle(true)}
            className="flex-1 text-left text-sm font-medium text-[var(--color-text)] hover:text-[var(--color-primary)] transition-colors truncate"
            title="Click to rename"
          >
            {note?.title}
          </button>
        )}
        <div className="flex items-center gap-3 shrink-0 text-xs text-[var(--color-text-muted)]">
          <TextSizeButtons onStep={adjustFontSize} />
          <select
            value={note?.docType ?? 'note'}
            onChange={e =>
              updateNote.mutate({ noteId, docType: e.target.value })
            }
            aria-label="Note type"
            className="px-2 py-1 rounded bg-white/5 border border-white/20 text-[var(--color-text)] focus:outline-none focus:border-[var(--color-primary)]"
          >
            {(Object.entries(DOC_TYPE_LABELS) as [DocType, string][]).map(
              ([val, label]) => (
                <option key={val} value={val}>
                  {label}
                </option>
              )
            )}
          </select>
          <button
            onClick={() => setShowHistory(v => !v)}
            aria-pressed={showHistory}
            className={`px-2 py-1 rounded border transition-colors ${
              showHistory
                ? 'border-[var(--color-primary)] text-[var(--color-primary)]'
                : 'border-white/20 hover:text-[var(--color-text)]'
            }`}
            title="Earlier versions of this note"
          >
            History
          </button>
          <span className={statusColor}>{statusLabel}</span>
        </div>
      </div>

      {showHistory && (
        <div className="max-h-[40%] flex flex-col border-b border-white/10 shrink-0">
          <NoteHistory
            noteId={noteId}
            onRestored={restored => {
              autosave.cancel();
              resetRevision(documentKey('note', noteId), restored.revision);
              setContent(restored.content);
              setTitle(restored.title);
              setSaveStatus('saved');
            }}
          />
        </div>
      )}

      {conflict.conflict && (
        <ConflictBanner
          onKeepMine={() => void conflict.keepMine(content)}
          onLoadLatest={() => void conflict.loadLatest()}
        />
      )}

      <ProseEditor
        kind="note"
        value={content}
        onChange={handleContentChange}
        projectId={note?.projectId}
        documentKey={documentKey('note', noteId)}
        placeholder="Write your note…"
        fontSize={fontSize}
        // One colour, as ChapterEditor: a note the discussion wrote is the
        // normal colour, one typed by hand blue.
        className={fieldClass(note?.content, note?.authorship, 'content', 'u')}
      />
    </div>
  );
}
