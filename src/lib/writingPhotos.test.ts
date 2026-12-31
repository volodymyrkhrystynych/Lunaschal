import { describe, expect, it } from 'vitest';
import {
  countWords,
  insertPhotos,
  joinSegments,
  removePhoto,
  splitPhotos,
} from './writingPhotos';

describe('writing photos', () => {
  const text = 'One.\n![](photo:A)\nTwo.';

  it('splits and joins without changing the text', () => {
    expect(splitPhotos(text)).toEqual({
      texts: ['One.\n', '\nTwo.'],
      photos: ['A'],
    });
    expect(joinSegments(splitPhotos(text))).toBe(text);
  });

  it('puts a photo on its own line at the cursor', () => {
    expect(insertPhotos('One.Two.', 0, 4, ['A'])).toBe(
      'One.\n![](photo:A)\nTwo.'
    );
    expect(insertPhotos(text, 1, 5, ['B'])).toBe(`${text}\n![](photo:B)`);
  });

  it('removes a photo and the line it had', () => {
    expect(removePhoto(text, 0)).toBe('One.\nTwo.');
  });

  it('does not count a marker as a word', () => {
    expect(countWords(text)).toBe(2);
    expect(countWords('a![](photo:A)b')).toBe(2);
  });
});
