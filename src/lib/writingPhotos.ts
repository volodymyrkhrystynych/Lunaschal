// Photos inside a chapter or note. The text holds `![](photo:<id>)` where the
// picture sits (backend/writing/photos.py); the editor shows it as a picture
// between two boxes of text.

const MARKER = /!\[\]\(photo:([0-9A-Za-z_-]+)\)/g;

export const photoMarker = (id: string) => `![](photo:${id})`;

export interface PhotoSegments {
  /** One more text than there are photos; any of them may be empty. */
  texts: string[];
  photos: string[];
}

export function splitPhotos(content: string): PhotoSegments {
  const texts: string[] = [];
  const photos: string[] = [];
  let from = 0;
  for (const match of content.matchAll(MARKER)) {
    texts.push(content.slice(from, match.index));
    photos.push(match[1]);
    from = match.index + match[0].length;
  }
  texts.push(content.slice(from));
  return { texts, photos };
}

export function joinSegments({ texts, photos }: PhotoSegments): string {
  return texts.reduce(
    (out, text, i) =>
      out + text + (i < photos.length ? photoMarker(photos[i]) : ''),
    ''
  );
}

/** `ids` put into text box `segment` at `offset`, each on its own line. */
export function insertPhotos(
  content: string,
  segment: number,
  offset: number,
  ids: string[]
): string {
  const { texts, photos } = splitPhotos(content);
  const at = Math.min(segment, texts.length - 1);
  const head = texts[at].slice(0, offset);
  const tail = texts[at].slice(offset);
  const added = ids.map(photoMarker).join('\n');
  texts[at] =
    head +
    (head && !head.endsWith('\n') ? '\n' : '') +
    added +
    (tail && !tail.startsWith('\n') ? '\n' : '') +
    tail;
  return joinSegments({ texts, photos });
}

export function removePhoto(content: string, index: number): string {
  const { texts, photos } = splitPhotos(content);
  const before = texts[index];
  let after = texts[index + 1];
  if (before.endsWith('\n') && after.startsWith('\n')) after = after.slice(1);
  texts.splice(index, 2, before + after);
  photos.splice(index, 1);
  return joinSegments({ texts, photos });
}

export function countWords(content: string): number {
  return content.replace(MARKER, ' ').split(/\s+/).filter(Boolean).length;
}
