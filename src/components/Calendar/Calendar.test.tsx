// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, fireEvent, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api, type CalendarEvent } from '../../hooks/api';
import { Calendar } from './index';

vi.mock('../../hooks/api', () => ({
  api: {
    calendar: {
      listByRange: vi.fn(),
      listByWeek: vi.fn(),
      listByDate: vi.fn(),
      reading: vi.fn().mockResolvedValue([]),
      activity: vi.fn().mockResolvedValue([]),
      sleep: { get: vi.fn() },
      moveOccurrence: vi.fn(),
      transcribe: vi.fn(),
      tags: vi.fn(),
      get: vi.fn(),
      findRelatedJournals: vi.fn(),
      create: vi.fn(),
      update: vi.fn(),
      delete: vi.fn(),
      skipOccurrence: vi.fn(),
      endSeries: vi.fn(),
      updateFrom: vi.fn(),
      linkJournal: vi.fn(),
      unlinkJournal: vi.fn(),
    },
  },
}));

const event = (over: Partial<CalendarEvent> = {}): CalendarEvent => ({
  id: 'e1',
  title: 'Work',
  description: null,
  date: '2026-02-04',
  time: '09:00',
  endTime: '17:00',
  allDay: false,
  tags: null,
  journalId: null,
  createdAt: '',
  repeatFreq: null,
  repeatInterval: null,
  repeatByweekday: null,
  repeatUntil: null,
  categoryTags: null,
  classifiedAt: null,
  classificationError: null,
  ...over,
});

// February 2026 starts on a Sunday and has 28 days — exactly four weeks, the
// month most likely to expose a grid that sizes itself off its content.
const FEB_2026 = new Date(2026, 1, 15, 12, 0);

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  vi.setSystemTime(FEB_2026);
  // Desktop layout: useIsMobile reads matchMedia, absent in jsdom.
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }));
  vi.mocked(api.calendar.listByRange).mockResolvedValue([]);
  vi.mocked(api.calendar.listByWeek).mockResolvedValue([]);
  vi.mocked(api.calendar.listByDate).mockResolvedValue([]);
  vi.mocked(api.calendar.sleep.get).mockResolvedValue({
    date: '2026-02-15',
    wakeAt: null,
    sleepAt: null,
    wakeSource: null,
    sleepSource: null,
    previousSleepAt: null,
    nextWakeAt: null,
  });
  vi.mocked(api.calendar.tags).mockResolvedValue([]);
  vi.mocked(api.calendar.findRelatedJournals).mockResolvedValue([]);
  vi.mocked(api.calendar.create).mockResolvedValue({ id: 'new' });
  vi.mocked(api.calendar.skipOccurrence).mockResolvedValue({ success: true });
  vi.mocked(api.calendar.delete).mockResolvedValue({ success: true });
  vi.mocked(api.calendar.update).mockResolvedValue({ success: true });
  vi.mocked(api.calendar.endSeries).mockResolvedValue({
    success: true,
    deleted: false,
  });
  vi.mocked(api.calendar.updateFrom).mockResolvedValue({
    id: 'new',
    split: true,
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.clearAllMocks();
});

function renderCalendar() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <Calendar />
    </QueryClientProvider>
  );
}

describe('month grid layout', () => {
  it('renders six rows even for a four-week month', async () => {
    const { container } = renderCalendar();
    await waitFor(() =>
      expect(
        container.querySelectorAll('[data-testid="month-cell"]')
      ).toHaveLength(42)
    );
  });

  it('sizes rows off the available height, not the grid width', async () => {
    // aspect-square cells overflow a short window and the clipped weeks are
    // unreachable — the bug this view is fixing.
    const { container } = renderCalendar();
    const grid = await screen.findByTestId('month-grid');
    expect(grid.className).toContain('grid-rows-6');
    expect(grid.className).toContain('min-h-0');
    expect(container.innerHTML).not.toContain('aspect-square');
  });

  it('fetches the whole visible grid, not just the month', async () => {
    renderCalendar();
    // Feb 2026 is a clean 4-week month, so the grid runs Feb 1 - Mar 14.
    await waitFor(() =>
      expect(api.calendar.listByRange).toHaveBeenCalledWith(
        '2026-02-01',
        '2026-03-14'
      )
    );
  });
});

// Open the details modal on the Feb 4 occurrence of a Mon-Fri series.
async function openRecurringEvent() {
  vi.mocked(api.calendar.listByRange).mockResolvedValue([
    event({
      date: '2026-02-04',
      occurrenceDate: '2026-02-04',
      isRecurring: true,
    }),
  ]);
  vi.mocked(api.calendar.get).mockResolvedValue(
    event({
      repeatFreq: 'weekly',
      repeatInterval: 1,
      repeatByweekday: '1,2,3,4,5',
    })
  );
  renderCalendar();
  fireEvent.click(await screen.findByText(/Work/));
  return screen.findByText('weekdays', { exact: false });
}

describe('recurring occurrences', () => {
  it('renders one badged chip per occurrence of a series', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({
        date: '2026-02-02',
        occurrenceDate: '2026-02-02',
        isRecurring: true,
      }),
      event({
        date: '2026-02-03',
        occurrenceDate: '2026-02-03',
        isRecurring: true,
      }),
    ]);
    renderCalendar();
    // Same series id on both — they must not collide as React keys.
    const chips = await screen.findAllByText(/Work/);
    expect(chips.length).toBeGreaterThanOrEqual(2);
    expect(chips[0].textContent).toContain('↻');
  });

  it('opens the details modal from a month cell', async () => {
    // The old month view had no per-event click target, so the modal was
    // unreachable from it.
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({
        date: '2026-02-04',
        occurrenceDate: '2026-02-04',
        isRecurring: true,
      }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(
      event({
        repeatFreq: 'weekly',
        repeatInterval: 1,
        repeatByweekday: '1,2,3,4,5',
      })
    );
    renderCalendar();
    fireEvent.click(await screen.findByText(/Work/));
    expect(await screen.findByText('weekdays', { exact: false })).toBeTruthy();
  });

  it('offers occurrence-vs-series delete for a recurring event', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({
        date: '2026-02-04',
        occurrenceDate: '2026-02-04',
        isRecurring: true,
      }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(
      event({
        repeatFreq: 'weekly',
        repeatInterval: 1,
        repeatByweekday: '1,2,3,4,5',
      })
    );
    renderCalendar();
    fireEvent.click(await screen.findByText(/Work/));
    fireEvent.click(await screen.findByText('Delete'));
    fireEvent.click(await screen.findByText('This occurrence'));
    await waitFor(() =>
      expect(api.calendar.skipOccurrence).toHaveBeenCalledWith(
        'e1',
        '2026-02-04'
      )
    );
    expect(api.calendar.delete).not.toHaveBeenCalled();
  });

  it('ends the series from this date instead of erasing history', async () => {
    // Cancelling an ongoing commitment must leave the days already lived alone.
    await openRecurringEvent();
    fireEvent.click(await screen.findByText('Delete'));
    fireEvent.click(await screen.findByText('This and future'));
    await waitFor(() =>
      expect(api.calendar.endSeries).toHaveBeenCalledWith('e1', '2026-02-04')
    );
    expect(api.calendar.delete).not.toHaveBeenCalled();
  });

  it('still offers an outright delete for a series created by mistake', async () => {
    await openRecurringEvent();
    fireEvent.click(await screen.findByText('Delete'));
    fireEvent.click(await screen.findByText('Whole series'));
    await waitFor(() => expect(api.calendar.delete).toHaveBeenCalledWith('e1'));
    expect(api.calendar.endSeries).not.toHaveBeenCalled();
  });

  it('deletes a one-off outright, with no occurrence prompt', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Dentist', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(event({ title: 'Dentist' }));
    renderCalendar();
    fireEvent.click(await screen.findByText(/Dentist/));
    fireEvent.click(await screen.findByText('Delete Event'));
    await waitFor(() => expect(api.calendar.delete).toHaveBeenCalledWith('e1'));
  });
});

describe('editing a recurring event', () => {
  it('restores the selected event and its unsaved edit after a reload', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([event()]);
    vi.mocked(api.calendar.get).mockResolvedValue(event());
    const first = renderCalendar();
    fireEvent.click(await screen.findByText(/Work/));
    fireEvent.click(await screen.findByText('Edit'));
    fireEvent.change(screen.getByDisplayValue('Work'), {
      target: { value: 'Corrected calendar title' },
    });
    first.unmount();
    const second = renderCalendar();
    await screen.findByDisplayValue('Corrected calendar title');
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() =>
      expect(api.calendar.update).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({ title: 'Corrected calendar title' })
      )
    );
    await waitFor(() => expect(screen.queryByText('Save')).toBeNull());
    second.unmount();
    renderCalendar();
    expect(screen.queryByDisplayValue('Corrected calendar title')).toBeNull();
  });

  it('splits the series so past occurrences keep their old values', async () => {
    await openRecurringEvent();
    fireEvent.click(screen.getByText('Edit'));
    fireEvent.change(screen.getByLabelText('Start time'), {
      target: { value: '10:00' },
    });
    fireEvent.change(screen.getByLabelText('End time'), {
      target: { value: '18:00' },
    });
    fireEvent.click(screen.getByText('Save'));
    // A recurring edit must ask before it can rewrite anything.
    fireEvent.click(await screen.findByText('This and future'));

    await waitFor(() =>
      expect(api.calendar.updateFrom).toHaveBeenCalledWith(
        'e1',
        '2026-02-04',
        expect.objectContaining({ time: '10:00', endTime: '18:00' })
      )
    );
    expect(api.calendar.update).not.toHaveBeenCalled();
  });

  it('rewrites every occurrence only when explicitly asked', async () => {
    await openRecurringEvent();
    fireEvent.click(screen.getByText('Edit'));
    fireEvent.change(screen.getByLabelText('Title'), {
      target: { value: 'Wrok' },
    });
    fireEvent.click(screen.getByText('Save'));
    fireEvent.click(await screen.findByText('All events'));

    await waitFor(() =>
      expect(api.calendar.update).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({ title: 'Wrok' })
      )
    );
    expect(api.calendar.updateFrom).not.toHaveBeenCalled();
  });

  it('saves a one-off directly, with no scope prompt', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Dentist', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(event({ title: 'Dentist' }));
    renderCalendar();
    fireEvent.click(await screen.findByText(/Dentist/));
    fireEvent.click(await screen.findByText('Edit'));
    fireEvent.change(screen.getByLabelText('Title'), {
      target: { value: 'Dentist checkup' },
    });
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() =>
      expect(api.calendar.update).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({ title: 'Dentist checkup' })
      )
    );
    expect(screen.queryByText('This and future')).toBeNull();
  });
});

describe('creating a recurring event', () => {
  it('sends the weekday rule for a Mon-Fri series', async () => {
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]); // Wednesday 2026-02-04
    fireEvent.click(screen.getByText('+ Add'));
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Work' },
    });

    const [start, end] = container.querySelectorAll('input[type="time"]');
    fireEvent.change(start, { target: { value: '09:00' } });
    fireEvent.change(end, { target: { value: '17:00' } });

    fireEvent.change(screen.getByRole('combobox'), {
      target: { value: 'weekly' },
    });
    // Weekly seeds the selected day (Wed = 3); add the rest of the workweek.
    for (const label of ['Mon', 'Tue', 'Thu', 'Fri']) {
      fireEvent.click(screen.getByLabelText(label));
    }
    fireEvent.click(screen.getByText('Save'));

    // `api.calendar.create` is the mutationFn itself, so React Query appends
    // its own context argument — assert on the payload, not the whole call.
    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    expect(vi.mocked(api.calendar.create).mock.calls[0][0]).toEqual(
      expect.objectContaining({
        title: 'Work',
        date: '2026-02-04',
        time: '09:00',
        endTime: '17:00',
        repeatFreq: 'weekly',
        repeatInterval: 1,
        repeatByweekday: [1, 2, 3, 4, 5],
      })
    );
  });

  it('sends an all-day yearly birthday with no times', async () => {
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]); // 2026-02-04
    fireEvent.click(screen.getByText('+ Add'));
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Birthday' },
    });

    fireEvent.click(screen.getByLabelText('All day'));
    // Ticking all-day retires the clock inputs rather than leaving them to
    // contradict the flag.
    expect(container.querySelectorAll('input[type="time"]')).toHaveLength(0);

    fireEvent.change(screen.getByRole('combobox'), {
      target: { value: 'yearly' },
    });
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    expect(vi.mocked(api.calendar.create).mock.calls[0][0]).toEqual(
      expect.objectContaining({
        title: 'Birthday',
        date: '2026-02-04',
        allDay: true,
        time: undefined,
        endTime: undefined,
        repeatFreq: 'yearly',
        repeatInterval: 1,
      })
    );
  });

  it('sends null recurrence for a plain one-off', async () => {
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]);
    fireEvent.click(screen.getByText('+ Add'));
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Dentist' },
    });
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    expect(vi.mocked(api.calendar.create).mock.calls[0][0]).toEqual(
      expect.objectContaining({
        title: 'Dentist',
        repeatFreq: null,
        repeatInterval: null,
        repeatByweekday: null,
      })
    );
  });
});

describe('a new event on today', () => {
  const openToday = async () => {
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[14]); // Sunday 2026-02-15, the mocked today
    fireEvent.click(screen.getByText('+ Add'));
  };

  it('ends now, and moving the start leaves the end alone', async () => {
    await openToday();
    const start = screen.getByLabelText('Start time') as HTMLInputElement;
    const end = screen.getByLabelText('End time') as HTMLInputElement;
    expect(start.value).toBe('11:30');
    expect(end.value).toBe('12:00');
    fireEvent.change(start, { target: { value: '09:00' } });
    expect(end.value).toBe('12:00');
  });

  it('offers a microphone but still wants a title with no clip', async () => {
    await openToday();
    expect(screen.getByTestId('calendar-event-transcribe')).toBeTruthy();
    expect(
      (screen.getByRole('button', { name: 'Save' }) as HTMLButtonElement)
        .disabled
    ).toBe(true);
  });

  it('closing it with + Add drops the draft, so reopening starts afresh', async () => {
    await openToday();
    fireEvent.change(screen.getByLabelText('Start time'), {
      target: { value: '09:00' },
    });
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Abandoned' },
    });
    fireEvent.click(screen.getByText('+ Add'));
    expect(screen.queryByLabelText('Start time')).toBeNull();
    fireEvent.click(screen.getByText('+ Add'));
    expect(
      (screen.getByLabelText('Start time') as HTMLInputElement).value
    ).toBe('11:30');
    expect(
      (screen.getByPlaceholderText('Event title') as HTMLInputElement).value
    ).toBe('');
  });

  // Past midnight the 15th's day is on the 16th's date, so the slot opens
  // there — but the date follows the start the event is saved with.
  const saveAfterMidnight = async (start?: string) => {
    vi.setSystemTime(new Date(2026, 1, 16, 1, 20));
    await openToday();
    if (start) {
      fireEvent.change(screen.getByLabelText('Start time'), {
        target: { value: start },
      });
    }
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Late' },
    });
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    return vi.mocked(api.calendar.create).mock.calls[0][0];
  };

  it('saves a slot past midnight on the next date', async () => {
    const payload = await saveAfterMidnight();
    expect(payload).toMatchObject({ date: '2026-02-16', time: '00:50' });
  });

  it('saves on the day itself once the start moves back before midnight', async () => {
    const payload = await saveAfterMidnight('22:00');
    expect(payload).toMatchObject({ date: '2026-02-15', time: '22:00' });
  });
});

// The `tags` column, `_SPLIT_COLUMNS` and the API type all shipped long before
// anything could write one — the pills rendered on an event nobody could tag.

describe('event tags', () => {
  it('sends the typed tags as a normalized array when creating an event', async () => {
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]); // 2026-02-04
    fireEvent.click(screen.getByText('+ Add'));
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Standup' },
    });
    fireEvent.change(screen.getByPlaceholderText('Tags (comma-separated)'), {
      target: { value: 'work, , meetings ' },
    });
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    const [payload] = vi.mocked(api.calendar.create).mock.calls[0];
    // Blanks dropped and whitespace trimmed here; lowercasing and deduping are
    // the backend's, which re-normalizes every payload.
    expect(payload.tags).toEqual(['work', 'meetings']);
  });

  it('filters the visible events down to a clicked tag', async () => {
    vi.mocked(api.calendar.tags).mockResolvedValue([
      { name: 'work', count: 1 },
      { name: 'personal', count: 1 },
    ]);
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ id: 'e1', title: 'Standup', tags: '["work"]' }),
      event({ id: 'e2', title: 'Dentist', tags: '["personal"]' }),
    ]);

    renderCalendar();
    expect(await screen.findByText('work 1')).toBeTruthy();
    // Both events are drawn in the grid before any filter is applied.
    expect(screen.getAllByText(/Standup/).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Dentist/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByText('work 1'));

    await waitFor(() => expect(screen.queryByText(/Dentist/)).toBeNull());
    expect(screen.getAllByText(/Standup/).length).toBeGreaterThan(0);

    // Clicking the same pill again is the way back out.
    fireEvent.click(screen.getByText('work 1'));
    await waitFor(() =>
      expect(screen.getAllByText(/Dentist/).length).toBeGreaterThan(0)
    );
  });

  it('draws no pill row at all when nothing is tagged', async () => {
    renderCalendar();
    await screen.findByTestId('month-grid');
    expect(document.querySelector('.tag-row')).toBeNull();
  });
});

describe('manual category tags', () => {
  it('sends checked categories on save, so the Journal feed can group by them without waiting on the AI classifier', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Dentist', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(event({ title: 'Dentist' }));
    renderCalendar();
    fireEvent.click(await screen.findByText(/Dentist/));
    fireEvent.click(await screen.findByText('Edit'));
    fireEvent.click(screen.getByLabelText('Work'));
    fireEvent.click(screen.getByLabelText('Family'));
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() =>
      expect(api.calendar.update).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({ categoryTags: ['work', 'family'] })
      )
    );
  });

  it('pre-checks whatever categories the event already carries', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Dentist', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(
      event({ title: 'Dentist', categoryTags: '["outside","exercise"]' })
    );
    renderCalendar();
    fireEvent.click(await screen.findByText(/Dentist/));
    fireEvent.click(await screen.findByText('Edit'));

    expect((screen.getByLabelText('Outside') as HTMLInputElement).checked).toBe(
      true
    );
    expect(
      (screen.getByLabelText('Exercise') as HTMLInputElement).checked
    ).toBe(true);
    expect((screen.getByLabelText('Work') as HTMLInputElement).checked).toBe(
      false
    );
  });

  it('shows the categories as pills once saved, in view mode', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Dentist', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(
      event({ title: 'Dentist', categoryTags: '["leisure"]' })
    );
    renderCalendar();
    fireEvent.click(await screen.findByText(/Dentist/));
    expect(await screen.findByText('Leisure')).toBeTruthy();
  });

  it('offers the same categories on the create form', async () => {
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]); // 2026-02-04
    fireEvent.click(screen.getByText('+ Add'));
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Gym' },
    });
    fireEvent.click(screen.getByLabelText('Exercise'));
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    expect(vi.mocked(api.calendar.create).mock.calls[0][0]).toEqual(
      expect.objectContaining({ title: 'Gym', categoryTags: ['exercise'] })
    );
  });

  it('omits categoryTags entirely when none are checked, leaving the event to the classifier', async () => {
    // Sending an empty list stamps `classified_at` server-side, which would
    // retire every hand-created event from the AI classifier for good.
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]);
    fireEvent.click(screen.getByText('+ Add'));
    fireEvent.change(screen.getByPlaceholderText('Event title'), {
      target: { value: 'Dentist' },
    });
    fireEvent.click(screen.getByText('Save'));

    await waitFor(() => expect(api.calendar.create).toHaveBeenCalled());
    expect(vi.mocked(api.calendar.create).mock.calls[0][0]).not.toHaveProperty(
      'categoryTags'
    );
  });
});

// The create form could set a repeat rule and the edit modal could not, so a
// mistyped recurrence could only be fixed by deleting the series and typing
// the whole event again.
describe('editing the repeat rule', () => {
  it('opens the edit form with the stored rule already filled in', async () => {
    await openRecurringEvent();
    fireEvent.click(await screen.findByText('Edit'));

    expect((screen.getByLabelText('Repeats') as HTMLSelectElement).value).toBe(
      'weekly'
    );
    expect(
      (screen.getByLabelText('Repeat interval') as HTMLInputElement).value
    ).toBe('1');
    for (const day of ['Mon', 'Tue', 'Wed', 'Thu', 'Fri']) {
      expect(screen.getByLabelText(day).getAttribute('aria-pressed')).toBe(
        'true'
      );
    }
    expect(screen.getByLabelText('Sat').getAttribute('aria-pressed')).toBe(
      'false'
    );
  });

  it('counts years, not months, for a yearly rule', async () => {
    // What the interval box says it is counting is the only thing telling the
    // two apart, and it used to say "month(s)" for both.
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Birthday', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(
      event({ title: 'Birthday', repeatFreq: 'yearly', repeatInterval: 2 })
    );
    renderCalendar();
    fireEvent.click(await screen.findByText(/Birthday/));
    fireEvent.click(await screen.findByText('Edit'));

    const unit = screen
      .getByLabelText('Repeat interval')
      .closest('label')?.textContent;
    expect(unit).toContain('year(s)');
    expect(unit).not.toContain('month(s)');
  });

  it('sends the edited rule with the rest of the change', async () => {
    await openRecurringEvent();
    fireEvent.click(await screen.findByText('Edit'));
    fireEvent.change(screen.getByLabelText('Repeat interval'), {
      target: { value: '2' },
    });
    fireEvent.click(screen.getByLabelText('Fri')); // drop Friday
    fireEvent.change(screen.getByLabelText('Repeat until'), {
      target: { value: '2026-12-31' },
    });
    fireEvent.click(screen.getByText('Save'));
    // A recurring event still asks which occurrences the change covers.
    fireEvent.click(await screen.findByText('This and future'));

    await waitFor(() =>
      expect(api.calendar.updateFrom).toHaveBeenCalledWith(
        'e1',
        '2026-02-04',
        expect.objectContaining({
          repeatFreq: 'weekly',
          repeatInterval: 2,
          repeatByweekday: [1, 2, 3, 4],
          repeatUntil: '2026-12-31',
        })
      )
    );
  });

  it('turns a series back into a one-off by clearing every repeat column', async () => {
    await openRecurringEvent();
    fireEvent.click(await screen.findByText('Edit'));
    fireEvent.change(screen.getByLabelText('Repeats'), {
      target: { value: '' },
    });
    fireEvent.click(screen.getByText('Save'));
    fireEvent.click(await screen.findByText('All events'));

    await waitFor(() =>
      expect(api.calendar.update).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({
          repeatFreq: null,
          repeatInterval: null,
          repeatByweekday: null,
          repeatUntil: null,
        })
      )
    );
  });

  it('adds a rule to a one-off, seeding the weekday from the day being edited', async () => {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ title: 'Dentist', date: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(event({ title: 'Dentist' }));
    renderCalendar();
    fireEvent.click(await screen.findByText(/Dentist/));
    fireEvent.click(await screen.findByText('Edit'));
    fireEvent.change(screen.getByLabelText('Repeats'), {
      target: { value: 'weekly' },
    });
    fireEvent.click(screen.getByText('Save'));

    // No scope question: a one-off has no other occurrences to disagree about.
    await waitFor(() =>
      expect(api.calendar.update).toHaveBeenCalledWith(
        'e1',
        expect.objectContaining({
          repeatFreq: 'weekly',
          repeatInterval: 1,
          repeatByweekday: [3], // 2026-02-04 is a Wednesday
        })
      )
    );
  });
});

describe('the day timeline on a desktop', () => {
  // The zoom is a standing preference, not a draft, so setup.ts's draft sweep
  // does not clear it — left behind, it would decide the starting level of
  // whatever test ran next.
  beforeEach(() => localStorage.removeItem('lunaschal:calendarDayZoom'));
  afterEach(() => localStorage.removeItem('lunaschal:calendarDayZoom'));

  // It used to be reachable only on a phone, and it is the only view where an
  // event can be placed and re-timed by dragging it.
  it('is one of the three views the toggle offers', async () => {
    renderCalendar();
    await waitFor(() => expect(api.calendar.listByRange).toHaveBeenCalled());
    expect(screen.getByRole('button', { name: 'Day' })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Day' }));
    await waitFor(() => expect(api.calendar.listByDate).toHaveBeenCalled());
    // The same header the phone gets, zoom control and all.
    expect(screen.getByLabelText('Previous day')).toBeTruthy();
    expect(screen.getByTestId('calendar-day-zoom')).toBeTruthy();
  });

  it('opens the day that was selected in the month grid', async () => {
    // Otherwise picking a date and hitting Day silently lands on today.
    const { container } = renderCalendar();
    const cells = await waitFor(() => {
      const found = container.querySelectorAll('[data-testid="month-cell"]');
      expect(found).toHaveLength(42);
      return found;
    });
    fireEvent.click(cells[3]); // Wednesday 2026-02-04
    fireEvent.click(screen.getByRole('button', { name: 'Day' }));
    await waitFor(() =>
      expect(api.calendar.listByDate).toHaveBeenCalledWith('2026-02-04')
    );
  });

  it('steps the zoom and stops at each end', async () => {
    renderCalendar();
    fireEvent.click(screen.getByRole('button', { name: 'Day' }));
    const level = await screen.findByTestId('calendar-day-zoom');
    expect(level.textContent).toBe('2x'); // the shipped default

    fireEvent.click(screen.getByLabelText('Longer day'));
    expect(level.textContent).toBe('3x');
    // At the top of the range the control says so rather than wrapping round.
    expect(
      (screen.getByLabelText('Longer day') as HTMLButtonElement).disabled
    ).toBe(true);

    fireEvent.click(screen.getByLabelText('Shorter day'));
    fireEvent.click(screen.getByLabelText('Shorter day'));
    expect(level.textContent).toBe('1x');
    expect(
      (screen.getByLabelText('Shorter day') as HTMLButtonElement).disabled
    ).toBe(true);
  });
});

describe('what an automatic event was made from', () => {
  async function open(overrides: Record<string, unknown>) {
    vi.mocked(api.calendar.listByRange).mockResolvedValue([
      event({ date: '2026-02-04', occurrenceDate: '2026-02-04' }),
    ]);
    vi.mocked(api.calendar.get).mockResolvedValue(
      event(overrides as Parameters<typeof event>[0])
    );
    renderCalendar();
    fireEvent.click(await screen.findByText(/Work/));
  }

  it('shows the source entry with its photos', async () => {
    await open({
      journalId: 'j1',
      linkedJournals: [
        {
          id: 'j1',
          title: 'Park day',
          content: 'we walked',
          attachments: [{ id: 'a1', kind: 'image', name: 'swings' }],
        },
      ],
    });
    const photo = await screen.findByAltText('swings');
    expect(photo.getAttribute('src')).toBe('/api/journal/attachments/a1/file');
    expect(screen.queryByText('Unlink')).toBeNull();
  });

  it('shows the day map for a trail event, at its current version', async () => {
    await open({
      mapDay: '2026-02-04',
      mapImageUrl: '/api/location/days/2026-02-04/map.png?v=abc',
    });
    const map = await screen.findByAltText('Map of 2026-02-04');
    expect(map.getAttribute('src')).toBe(
      '/api/location/days/2026-02-04/map.png?v=abc'
    );
    expect(screen.getByText('Made from your location trail')).toBeTruthy();
  });

  it('shows no map when the day has none to draw', async () => {
    await open({ mapDay: '2026-02-04', mapImageUrl: null });
    await screen.findByText('Edit');
    expect(screen.queryByAltText('Map of 2026-02-04')).toBeNull();
    expect(screen.queryByText('Made from your location trail')).toBeNull();
  });

  it('hides the map when its picture fails to load', async () => {
    await open({
      mapDay: '2026-02-04',
      mapImageUrl: '/api/location/days/2026-02-04/map.png?v=abc',
    });
    fireEvent.error(await screen.findByAltText('Map of 2026-02-04'));
    expect(screen.queryByAltText('Map of 2026-02-04')).toBeNull();
    expect(screen.queryByText('Made from your location trail')).toBeNull();
  });
});
