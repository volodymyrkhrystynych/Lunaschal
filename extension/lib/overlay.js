/**
 * Where the floating bar sits.
 *
 * Pure geometry, so it can be tested without a page: the content script passes
 * the bar's size and the visible viewport, and moves the bar where this says.
 *
 * The viewport is the *visual* one (`window.visualViewport`), not the layout
 * one, because on an iPhone the keyboard shrinks only the visual viewport — a
 * bar positioned against the layout viewport sits under the keyboard exactly
 * when someone is typing into a form, which is when it is needed.
 */

export const MARGIN = 12;

/**
 * Keep the bar wholly on screen, inside a margin, above the keyboard.
 *
 * `position` is the bar's top-left in visual-viewport coordinates;
 * `viewport` is `{ width, height }` of what is visible.
 */
export function clampPosition(position, size, viewport) {
  const maxX = Math.max(MARGIN, viewport.width - size.width - MARGIN);
  const maxY = Math.max(MARGIN, viewport.height - size.height - MARGIN);
  return {
    x: Math.round(Math.min(Math.max(position.x, MARGIN), maxX)),
    y: Math.round(Math.min(Math.max(position.y, MARGIN), maxY)),
  };
}

/** Bottom right until moved: out of the way of most forms' left-aligned labels. */
export function defaultPosition(size, viewport) {
  return clampPosition(
    { x: viewport.width - size.width - MARGIN, y: viewport.height - size.height - MARGIN },
    size,
    viewport
  );
}

/**
 * Remembered per site as fractions of the viewport rather than pixels, so a
 * position chosen in portrait still lands on the same side in landscape, and a
 * keyboard opening pushes the bar up rather than off the bottom.
 */
export function toStored(position, size, viewport) {
  const spanX = Math.max(1, viewport.width - size.width);
  const spanY = Math.max(1, viewport.height - size.height);
  return { fx: position.x / spanX, fy: position.y / spanY };
}

export function fromStored(stored, size, viewport) {
  if (!stored || typeof stored.fx !== 'number' || typeof stored.fy !== 'number') {
    return defaultPosition(size, viewport);
  }
  return clampPosition(
    {
      x: stored.fx * (viewport.width - size.width),
      y: stored.fy * (viewport.height - size.height),
    },
    size,
    viewport
  );
}

/** The storage key: one position per site, since each form's layout differs. */
export function storageKey(hostname) {
  return `overlay:${String(hostname || '').toLowerCase()}`;
}

/**
 * A pointer that moved less than this is a tap on a button, not a drag. On a
 * phone a finger always wanders a little, and treating every tap as a tiny drag
 * swallows the click.
 */
export const DRAG_THRESHOLD = 6;

export function isDrag(start, current) {
  return Math.hypot(current.x - start.x, current.y - start.y) >= DRAG_THRESHOLD;
}
