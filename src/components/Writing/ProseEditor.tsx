import { Fragment, useEffect, useRef, useState } from 'react';
import { api } from '../../hooks/api';
import {
  insertPhotos,
  joinSegments,
  removePhoto,
  splitPhotos,
} from '../../lib/writingPhotos';
import { readCursor, saveCursor } from '../../lib/writingLast';

interface Props {
  value: string;
  onChange: (value: string) => void;
  projectId: string | undefined;
  documentKey: string;
  placeholder: string;
  fontSize: number;
  className: string;
  kind: 'chapter' | 'note';
}

// A text box grows with its text by sharing a grid cell with an invisible copy
// of it, which needs no measuring and works in every browser.
const CELL =
  '[grid-area:1/1/2/2] whitespace-pre-wrap break-words m-0 p-0 border-0 font-[inherit]';

/** The page of a chapter or note: text boxes with the photos between them. */
export function ProseEditor({
  value,
  onChange,
  projectId,
  documentKey,
  placeholder,
  fontSize,
  className,
  kind,
}: Props) {
  const [problem, setProblem] = useState('');
  const boxes = useRef<(HTMLTextAreaElement | null)[]>([]);
  // The upload takes a moment and typing doesn't stop for it.
  const latest = useRef(value);
  latest.current = value;
  const restored = useRef(false);
  const { texts, photos } = splitPhotos(value);

  useEffect(() => {
    if (restored.current || !value) return;
    restored.current = true;
    let at = readCursor(documentKey);
    const parts = splitPhotos(value).texts;
    let index = 0;
    while (index < parts.length - 1 && at > parts[index].length) {
      at -= parts[index].length;
      index += 1;
    }
    const box = boxes.current[index];
    if (!box || !at) return;
    box.focus();
    box.setSelectionRange(at, at);
  }, [value, documentKey]);

  const remember = (index: number, box: HTMLTextAreaElement) => {
    const before = texts.slice(0, index).reduce((n, t) => n + t.length, 0);
    saveCursor(documentKey, before + box.selectionStart);
  };

  const addPhotos = async (files: File[], index: number, offset: number) => {
    if (!projectId || files.length === 0) return;
    setProblem('');
    try {
      const ids: string[] = [];
      for (const file of files) {
        ids.push((await api.writing.uploadPhoto(projectId, file)).id);
      }
      onChange(insertPhotos(latest.current, index, offset, ids));
    } catch {
      setProblem("The photo didn't upload. Paste it again when you're online.");
    }
  };

  const images = (list: FileList | undefined | null) =>
    Array.from(list ?? []).filter(file => file.type.startsWith('image/'));

  return (
    <div className="flex-1 overflow-y-auto">
      {problem && (
        <div role="alert" className="px-6 pt-3 text-xs text-red-400">
          {problem}
        </div>
      )}
      <div
        className="max-w-[44rem] mx-auto min-h-full flex flex-col p-6 leading-relaxed"
        style={{ fontSize: `${fontSize}px` }}
      >
        {texts.map((text, index) => (
          <Fragment key={index}>
            <div
              data-replica={`${text} `}
              className={`grid after:content-[attr(data-replica)] after:invisible after:whitespace-pre-wrap after:break-words after:[grid-area:1/1/2/2] ${index === texts.length - 1 ? 'flex-1' : ''}`}
            >
              <textarea
                ref={box => {
                  boxes.current[index] = box;
                }}
                {...{ [`data-${kind}-editor`]: true }}
                rows={1}
                value={text}
                placeholder={photos.length === 0 ? placeholder : ''}
                aria-label={
                  photos.length ? `Text ${index + 1}` : `${kind} text`
                }
                spellCheck
                style={{ fontSize: `${fontSize}px` }}
                className={`${CELL} resize-none overflow-hidden bg-transparent focus:outline-none placeholder:text-[var(--color-text-muted)] ${className}`}
                onChange={e => {
                  const next = [...texts];
                  next[index] = e.target.value;
                  onChange(joinSegments({ texts: next, photos }));
                  remember(index, e.target);
                }}
                onSelect={e => remember(index, e.currentTarget)}
                onPaste={e => {
                  const files = images(e.clipboardData?.files);
                  if (!files.length) return;
                  e.preventDefault();
                  void addPhotos(files, index, e.currentTarget.selectionStart);
                }}
                onDragOver={e => e.preventDefault()}
                onDrop={e => {
                  const files = images(e.dataTransfer?.files);
                  if (!files.length) return;
                  e.preventDefault();
                  void addPhotos(files, index, e.currentTarget.selectionStart);
                }}
              />
            </div>
            {index < photos.length && (
              <figure className="relative group my-3 self-center">
                <img
                  src={api.writing.photoUrl(photos[index])}
                  alt="Pasted"
                  className="max-w-full max-h-[70vh] rounded"
                />
                <button
                  type="button"
                  aria-label="Remove photo"
                  onClick={() => onChange(removePhoto(value, index))}
                  className="absolute top-2 right-2 px-2 rounded bg-black/70 text-white text-sm opacity-60 hover:opacity-100"
                >
                  ×
                </button>
              </figure>
            )}
          </Fragment>
        ))}
      </div>
    </div>
  );
}
