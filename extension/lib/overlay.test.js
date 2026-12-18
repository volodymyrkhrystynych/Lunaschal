import { describe, expect, it } from 'vitest';
import {
  MARGIN,
  clampPosition,
  defaultPosition,
  fromStored,
  isDrag,
  storageKey,
  toStored,
} from './overlay.js';

const phone = { width: 390, height: 844 };
const withKeyboard = { width: 390, height: 500 };
const bar = { width: 300, height: 44 };

describe('placing the bar', () => {
  it('starts bottom right, inside the margin', () => {
    expect(defaultPosition(bar, phone)).toEqual({
      x: phone.width - bar.width - MARGIN,
      y: phone.height - bar.height - MARGIN,
    });
  });

  it('never leaves the screen, whatever it is dragged to', () => {
    expect(clampPosition({ x: -50, y: 2000 }, bar, phone)).toEqual({
      x: MARGIN,
      y: phone.height - bar.height - MARGIN,
    });
  });

  it('stays above the keyboard, which shrinks the visual viewport', () => {
    const at = fromStored(toStored(defaultPosition(bar, phone), bar, phone), bar, withKeyboard);
    expect(at.y + bar.height).toBeLessThanOrEqual(withKeyboard.height - MARGIN);
  });

  it('keeps a remembered spot on the same side across a rotation', () => {
    const topLeft = toStored({ x: MARGIN, y: MARGIN }, bar, phone);
    const landscape = { width: 844, height: 390 };
    const at = fromStored(topLeft, bar, landscape);
    expect(at.x).toBeLessThan(landscape.width / 2);
    expect(at.y).toBeLessThan(landscape.height / 2);
  });

  it('falls back to the default for nothing or junk in storage', () => {
    expect(fromStored(undefined, bar, phone)).toEqual(defaultPosition(bar, phone));
    expect(fromStored({ fx: 'a' }, bar, phone)).toEqual(defaultPosition(bar, phone));
  });

  it('copes with a bar wider than the screen', () => {
    expect(clampPosition({ x: 0, y: 0 }, { width: 500, height: 44 }, phone).x).toBe(MARGIN);
  });
});

describe('telling a tap from a drag', () => {
  it('lets a finger wander a little and still be a tap', () => {
    expect(isDrag({ x: 10, y: 10 }, { x: 13, y: 12 })).toBe(false);
    expect(isDrag({ x: 10, y: 10 }, { x: 30, y: 10 })).toBe(true);
  });
});

it('keys the remembered position by site', () => {
  expect(storageKey('Boards.Greenhouse.io')).toBe('overlay:boards.greenhouse.io');
});
