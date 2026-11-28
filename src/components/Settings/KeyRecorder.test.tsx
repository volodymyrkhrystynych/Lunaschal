// @vitest-environment jsdom
import { vi, it, expect, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { KeyRecorder } from './KeyRecorder';

afterEach(() => {
  vi.useRealTimers();
});

function record(value: string | null = null) {
  const onChange = vi.fn();
  render(<KeyRecorder value={value} onChange={onChange} />);
  fireEvent.click(screen.getByRole('button'));
  return onChange;
}

it('records Alt+F1 however long Alt is held before F1', () => {
  vi.useFakeTimers();
  const onChange = record();
  fireEvent.keyDown(window, { code: 'AltLeft' });
  // Reaching from Alt to F1 used to lose to a 500 ms timer that saved Alt alone.
  act(() => {
    vi.advanceTimersByTime(3000);
  });
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.keyDown(window, { code: 'F1' });
  expect(onChange).toHaveBeenCalledTimes(1);
  expect(onChange).toHaveBeenCalledWith('KEY_LEFTALT+KEY_F1');
});

it('orders modifiers canonically whatever order they were pressed in', () => {
  const onChange = record();
  fireEvent.keyDown(window, { code: 'ShiftRight' });
  fireEvent.keyDown(window, { code: 'ControlLeft' });
  fireEvent.keyDown(window, { code: 'KeyP' });
  expect(onChange).toHaveBeenCalledWith('KEY_LEFTCTRL+KEY_RIGHTSHIFT+KEY_P');
});

it('records a modifier on its own once it is released', () => {
  const onChange = record();
  fireEvent.keyDown(window, { code: 'AltRight' });
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.keyUp(window, { code: 'AltRight' });
  expect(onChange).toHaveBeenCalledWith('KEY_RIGHTALT');
});

it('keeps every modifier of a modifier-only combo released unevenly', () => {
  const onChange = record();
  fireEvent.keyDown(window, { code: 'ControlLeft' });
  fireEvent.keyDown(window, { code: 'AltLeft' });
  fireEvent.keyUp(window, { code: 'ControlLeft' });
  expect(onChange).not.toHaveBeenCalled();
  fireEvent.keyUp(window, { code: 'AltLeft' });
  expect(onChange).toHaveBeenCalledWith('KEY_LEFTCTRL+KEY_LEFTALT');
});

it('records a plain key on its own', () => {
  const onChange = record();
  fireEvent.keyDown(window, { code: 'F9' });
  expect(onChange).toHaveBeenCalledWith('KEY_F9');
});

it('ignores a stray key-up before anything is pressed', () => {
  const onChange = record();
  fireEvent.keyUp(window, { code: 'Enter' });
  expect(onChange).not.toHaveBeenCalled();
});
