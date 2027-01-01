// Where Writing was left, so it reopens there.
import type { Selection } from '../components/Writing/WritingNav';

const LAST = 'lunaschal:writingLast';
const cursorKey = (documentKey: string) =>
  `lunaschal:writingCursor:${documentKey}`;

export interface WritingPlace {
  projectId: string;
  selection: Selection;
}

export function readPlace(): WritingPlace {
  try {
    const stored = JSON.parse(localStorage.getItem(LAST) ?? 'null');
    if (stored && typeof stored.projectId === 'string') return stored;
  } catch {
    // Unreadable: start at the book list.
  }
  return { projectId: '', selection: null };
}

export function savePlace(place: WritingPlace): void {
  localStorage.setItem(LAST, JSON.stringify(place));
}

export function readCursor(documentKey: string): number {
  return Number(localStorage.getItem(cursorKey(documentKey))) || 0;
}

export function saveCursor(documentKey: string, position: number): void {
  localStorage.setItem(cursorKey(documentKey), String(position));
}
