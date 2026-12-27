// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, fireEvent, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import {
  api,
  type DelegateProposalRecord,
  type GamingExerciseItem,
} from '../../hooks/api';
import { DelegateProposals } from './DelegateProposals';

vi.mock('../../hooks/api', () => ({
  api: {
    chat: { resolveProposal: vi.fn() },
    todos: { update: vi.fn() },
    chatTodos: { update: vi.fn() },
    tasks: { complete: vi.fn(), uncomplete: vi.fn() },
    gaming: { logExercise: vi.fn() },
  },
}));

beforeEach(() => {
  vi.clearAllMocks();
});

function renderProposals(proposals: DelegateProposalRecord[]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <DelegateProposals messageId="m1" proposals={proposals} />
    </QueryClientProvider>
  );
}

const resolveProposal = () => vi.mocked(api.chat.resolveProposal);

describe('pending cards', () => {
  it('reviews reconstructed evidence and saves edited time and location', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { id: 'y1', kind: 'calendar', status: 'accepted', data: {} },
    });
    renderProposals([
      {
        id: 'y1',
        kind: 'calendar',
        status: 'pending',
        reconstructionDay: '2026-08-04',
        evidence: 'Morning chores described in the evening; times estimated.',
        sources: [
          {
            id: 'journal:j1',
            label: 'Evening recap',
            recordedAt: '2026-08-04T21:00:00',
          },
        ],
        data: {
          title: 'Chores',
          date: '2026-08-04',
          time: '07:00',
          endTime: '09:00',
          location: 'Home',
        },
      },
    ]);
    expect(screen.getByText('Suggested events from yesterday')).toBeTruthy();
    expect(
      screen.getByText(
        'Morning chores described in the evening; times estimated.'
      )
    ).toBeTruthy();
    expect(screen.getByText(/Evening recap/)).toBeTruthy();
    expect(screen.queryByLabelText('All day')).toBeNull();
    fireEvent.change(screen.getByLabelText('Location'), {
      target: { value: 'Work' },
    });
    fireEvent.change(screen.getByLabelText('From'), {
      target: { value: '08:00' },
    });
    fireEvent.click(screen.getByText('Approve event'));
    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        'y1',
        'accept',
        expect.objectContaining({
          location: 'Work',
          time: '08:00',
          date: '2026-08-04',
        })
      )
    );
  });

  it('offers a carried-over to-do under its own header and keeps it for today', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { id: 't1', kind: 'todo', status: 'accepted', data: {} },
    });
    renderProposals([
      {
        id: 't1',
        kind: 'todo',
        status: 'pending',
        carriedFrom: '2026-08-04',
        data: { title: 'Call the dentist', notes: 'before noon', priority: 3 },
      },
    ]);
    expect(
      screen.getByText('Carried over from yesterday — keep or dismiss')
    ).toBeTruthy();
    expect(screen.queryByText('Suggested events from yesterday')).toBeNull();
    expect(screen.getByText('before noon')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Title'), {
      target: { value: 'Call the dentist about the crown' },
    });
    fireEvent.click(screen.getByText('Add to today'));
    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        't1',
        'accept',
        expect.objectContaining({ title: 'Call the dentist about the crown' })
      )
    );
  });

  it('collapses an accepted carried-over to-do to what was added', () => {
    renderProposals([
      {
        id: 't1',
        kind: 'todo',
        status: 'accepted',
        carriedFrom: '2026-08-04',
        data: { title: 'Call the dentist' },
      },
    ]);
    expect(screen.getByText('Added to today: Call the dentist')).toBeTruthy();
  });

  it('renders a calendar proposal with its title, date and tags', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'calendar',
        status: 'pending',
        data: {
          title: 'Dentist appointment',
          date: '2026-08-05',
          tags: ['health'],
        },
      },
    ]);

    expect(screen.getByText('Save as calendar event?')).toBeTruthy();
    expect(screen.getByDisplayValue('Dentist appointment')).toBeTruthy();
    expect(screen.getByDisplayValue('2026-08-05')).toBeTruthy();
    expect(screen.getByDisplayValue('health')).toBeTruthy();
  });

  it('ticks category tags on a suggested event and sends them on accept', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { id: 'y1', kind: 'calendar', status: 'accepted', data: {} },
    });
    renderProposals([
      {
        id: 'y1',
        kind: 'calendar',
        status: 'pending',
        reconstructionDay: '2026-08-04',
        data: { title: 'Park with the kids', date: '2026-08-04' },
      },
    ]);

    fireEvent.click(screen.getByLabelText('Family'));
    fireEvent.click(screen.getByLabelText('Outside'));
    fireEvent.click(screen.getByText('Approve event'));

    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        'y1',
        'accept',
        expect.objectContaining({ categoryTags: ['family', 'outside'] })
      )
    );
  });

  it('unticking a category takes it back off the card', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'calendar',
        status: 'pending',
        data: { title: 'Gym', date: '2026-08-05', categoryTags: ['exercise'] },
      },
    ]);

    const exercise = screen.getByLabelText('Exercise') as HTMLInputElement;
    expect(exercise.checked).toBe(true);
    fireEvent.click(exercise);
    expect(
      (screen.getByLabelText('Exercise') as HTMLInputElement).checked
    ).toBe(false);
  });

  it('renders a calorie proposal', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'calorie',
        status: 'pending',
        data: { description: 'burger', calories: 650 },
      },
    ]);

    expect(screen.getByText('Log calories?')).toBeTruthy();
    expect(screen.getByDisplayValue('burger')).toBeTruthy();
    expect(screen.getByDisplayValue('650')).toBeTruthy();
  });

  it('renders a flashcards proposal', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'flashcards',
        status: 'pending',
        data: { topic: 'React hooks' },
      },
    ]);

    expect(screen.getByText('Generate flashcards?')).toBeTruthy();
    expect(screen.getByDisplayValue('React hooks')).toBeTruthy();
  });

  it('hides the clocks on an all-day event, which means the whole day', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'calendar',
        status: 'pending',
        data: { title: 'Holiday', date: '2026-08-05', allDay: true },
      },
    ]);

    expect(screen.queryByText('From')).toBeNull();
    fireEvent.click(screen.getByLabelText('All day'));
    expect(screen.getByText('From')).toBeTruthy();
  });

  it('names screenshot runs on one card, each editable and removable', async () => {
    resolveProposal().mockResolvedValue({
      proposal: {
        id: 's1',
        kind: 'screenshot_titles',
        status: 'accepted',
        data: {},
      },
    } as never);
    const flights = {
      entryId: 'E1',
      title: 'Comparing flights',
      date: '2026-10-28',
      time: '18:04',
      endTime: '18:41',
      shots: 6,
    };
    const lenses = {
      entryId: 'E2',
      title: 'Lighthouse lenses',
      date: '2026-10-27',
      time: '21:10',
      endTime: '21:10',
      shots: 1,
    };
    renderProposals([
      {
        id: 's1',
        kind: 'screenshot_titles',
        status: 'pending',
        data: { items: [flights, lenses] },
      },
    ]);

    expect(screen.getByText('Rename these screenshots?')).toBeTruthy();
    expect(screen.getByText('2026-10-27 21:10 · 1 shot')).toBeTruthy();
    fireEvent.change(
      screen.getByLabelText('Name for 2026-10-28 18:04–18:41 · 6 shots'),
      { target: { value: 'Booking Lviv' } }
    );
    fireEvent.click(
      screen.getByLabelText('Leave out 2026-10-27 21:10 · 1 shot')
    );
    // The last run can't be left out: Dismiss already says "none of these".
    expect(screen.queryByLabelText(/^Leave out/)).toBeNull();

    fireEvent.click(screen.getByText('Rename'));
    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith('m1', 's1', 'accept', {
        items: [{ ...flights, title: 'Booking Lviv' }],
      })
    );
  });

  it('accepting posts the card values for that proposal id', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { id: 'p1', kind: 'calendar', status: 'accepted', data: {} },
    } as never);
    const data = { title: 'Dentist appointment', date: '2026-08-05' };
    renderProposals([{ id: 'p1', kind: 'calendar', status: 'pending', data }]);

    fireEvent.click(screen.getByText('Save'));

    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith('m1', 'p1', 'accept', data)
    );
  });

  it('dismissing posts a dismiss action with no data', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { id: 'p1', kind: 'calendar', status: 'dismissed', data: {} },
    } as never);
    renderProposals([
      {
        id: 'p1',
        kind: 'calendar',
        status: 'pending',
        data: { title: 'Dentist appointment', date: '2026-08-05' },
      },
    ]);

    fireEvent.click(screen.getByText('Dismiss'));

    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        'p1',
        'dismiss',
        undefined
      )
    );
  });

  it('shows the server error inline and leaves the card actionable on failure', async () => {
    resolveProposal().mockRejectedValue(
      new Error('calories must be an integer from 0 to 20000')
    );
    renderProposals([
      {
        id: 'p1',
        kind: 'calorie',
        status: 'pending',
        data: { description: 'burger', calories: 650 },
      },
    ]);

    fireEvent.click(screen.getByText('Log'));

    expect(
      await screen.findByText('calories must be an integer from 0 to 20000')
    ).toBeTruthy();
    // Still pending — the user can retry rather than losing the card.
    expect(screen.getByText('Log')).toBeTruthy();
  });
});

describe('resolved cards', () => {
  it('says how many screenshot runs were renamed, and how many skipped', () => {
    renderProposals([
      {
        id: 's1',
        kind: 'screenshot_titles',
        status: 'accepted',
        data: { items: [] },
        result: {
          renamed: 1,
          skipped: [{ entryId: 'E2', reason: 'already named "Trip"' }],
        },
      },
    ]);
    expect(
      screen.getByText('Renamed 1 screenshot run — 1 skipped')
    ).toBeTruthy();
  });

  it('collapses an accepted proposal to a quiet line per kind', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'calendar',
        status: 'accepted',
        data: { title: 'Dentist appointment' },
        result: { id: 'cal1' },
      },
      {
        id: 'p2',
        kind: 'flashcards',
        status: 'accepted',
        data: { topic: 'React hooks' },
        result: { count: 4 },
      },
    ]);

    expect(screen.getByText('Saved to calendar')).toBeTruthy();
    expect(
      screen.getByText('Queued 4 cards for review in Learning')
    ).toBeTruthy();
    expect(screen.queryByText('Save as calendar event?')).toBeNull();
    expect(screen.queryByText('Save')).toBeNull();
  });

  it('collapses a dismissed proposal to "Dismissed" regardless of kind', () => {
    renderProposals([
      {
        id: 'p1',
        kind: 'calendar',
        status: 'dismissed',
        data: { title: 'Dentist appointment' },
      },
    ]);

    expect(screen.getByText('Dismissed')).toBeTruthy();
    expect(screen.queryByText('Save as calendar event?')).toBeNull();
  });
});

describe('the food card', () => {
  const foodProposal = (
    data: Record<string, unknown> = {}
  ): DelegateProposalRecord => ({
    id: 'p1',
    kind: 'food',
    status: 'pending',
    data: {
      dish: 'Vareniki',
      place: 'Movati',
      notes: 'really good',
      calories: 600,
      rating: 4,
      tags: [],
      ...data,
    },
  });

  it('shows every field the model filled in', () => {
    renderProposals([foodProposal()]);
    expect((screen.getByLabelText('Dish') as HTMLInputElement).value).toBe(
      'Vareniki'
    );
    expect((screen.getByLabelText('Place') as HTMLInputElement).value).toBe(
      'Movati'
    );
    expect((screen.getByLabelText('Calories') as HTMLInputElement).value).toBe(
      '600'
    );
    expect((screen.getByLabelText('Rating') as HTMLInputElement).value).toBe(
      '4'
    );
  });

  it('says the photo and the exact words come along', () => {
    // Neither is an editable field: both are resolved from the message itself
    // at accept time, so an edit cannot rewrite what was actually said.
    renderProposals([foodProposal()]);
    expect(screen.getByText(/exactly what you said/i)).toBeTruthy();
  });

  it('posts the edited values, not what was staged', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { id: 'p1', kind: 'food', status: 'accepted', data: {} },
    } as never);
    renderProposals([foodProposal()]);
    fireEvent.change(screen.getByLabelText('Dish'), {
      target: { value: 'Pierogi' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Log Meal' }));

    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        'p1',
        'accept',
        expect.objectContaining({ dish: 'Pierogi' })
      )
    );
  });

  it('clears a calorie count rather than sending an empty string', async () => {
    // Most meals are logged without a number; the backend refuses anything that
    // is not an integer or null.
    resolveProposal().mockResolvedValue({
      proposal: { id: 'p1', kind: 'food', status: 'accepted', data: {} },
    } as never);
    renderProposals([foodProposal()]);
    fireEvent.change(screen.getByLabelText('Calories'), {
      target: { value: '' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Log Meal' }));

    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        'p1',
        'accept',
        expect.objectContaining({ calories: null })
      )
    );
  });

  it('collapses to one line once accepted, saying whether calories went too', () => {
    renderProposals([
      {
        ...foodProposal(),
        status: 'accepted',
        result: { id: 'f1', photos: 1 },
      },
    ]);
    expect(screen.getByText('Saved to your food log')).toBeTruthy();

    renderProposals([
      {
        ...foodProposal(),
        status: 'accepted',
        result: { id: 'f1', photos: 1, calorieLogId: 'cl1' },
      },
    ]);
    expect(
      screen.getByText('Saved to your food log, with calories')
    ).toBeTruthy();
  });
});

describe('unlock_gaming', () => {
  it('shows the provisional rating and sends the GPU choice', async () => {
    resolveProposal().mockResolvedValue({
      proposal: {
        id: 'g1',
        kind: 'unlock_gaming',
        status: 'accepted',
        data: {},
      },
    });
    renderProposals([
      {
        id: 'g1',
        kind: 'unlock_gaming',
        status: 'pending',
        data: {
          day: '2026-11-11',
          rating: 3,
          open: ['Stretch'],
          pauseInference: true,
          stopAt: '23:00',
        },
      },
    ]);
    expect(screen.getByText('Today so far: ★★★☆☆')).toBeTruthy();
    expect(screen.getByText('Still open: Stretch')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('Also pause GPU inference'));
    fireEvent.click(screen.getByRole('button', { name: 'Unlock gaming' }));
    await waitFor(() => expect(resolveProposal()).toHaveBeenCalled());
    const [, , , data] = resolveProposal().mock.calls[0];
    expect(data).toMatchObject({
      pauseInference: false,
      rating: 3,
      stopAt: '23:00',
    });
  });

  it('lists the habits required before gaming and ticks one off', async () => {
    vi.mocked(api.tasks.complete).mockResolvedValue({ success: true });
    renderProposals([
      {
        id: 's1',
        kind: 'start_gaming',
        status: 'pending',
        data: {
          day: '2026-11-14',
          stopAt: null,
          required: [{ kind: 'habit', id: 'h1', title: 'Stretch' }],
        },
      },
    ]);
    expect(screen.getByText('Do these habits before gaming:')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Stretch/ }));
    await waitFor(() => expect(api.tasks.complete).toHaveBeenCalledWith('h1'));
    await waitFor(() => expect(screen.getByText('☑')).toBeTruthy());
  });

  it('redraws the required habits from the live card, not the first copy', () => {
    const card = (required: unknown[]) => [
      {
        id: 's2',
        kind: 'start_gaming',
        status: 'pending' as const,
        data: { day: '2026-11-14', stopAt: null, required },
      },
    ];
    const client = new QueryClient();
    const view = (required: unknown[]) => (
      <QueryClientProvider client={client}>
        <DelegateProposals messageId="m1" proposals={card(required)} />
      </QueryClientProvider>
    );
    const { rerender } = render(view([]));
    expect(screen.queryByText('Do these habits before gaming:')).toBeNull();
    rerender(view([{ kind: 'habit', id: 'h1', title: 'Read' }]));
    expect(screen.getByText('Do these habits before gaming:')).toBeTruthy();
    expect(screen.getByText('Read')).toBeTruthy();
  });

  it('lists each choice with its time and ticks a habit off', async () => {
    vi.mocked(api.tasks.complete).mockResolvedValue({ success: true });
    renderProposals([
      {
        id: 'e1',
        kind: 'extend_gaming',
        status: 'pending',
        data: {
          day: '2026-11-11',
          choices: [
            { kind: 'habit', id: 'h1', title: 'Stretch', minutes: 5 },
            { kind: 'todo', id: 't1', title: 'Taxes' },
          ],
        },
      },
    ]);
    expect(screen.getByText('Stretch · ~5 m')).toBeTruthy();
    expect(screen.getByText('Taxes')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Stretch/ }));
    await waitFor(() => expect(api.tasks.complete).toHaveBeenCalledWith('h1'));
    expect(api.todos.update).not.toHaveBeenCalled();
  });

  it('needs a stop time, and ticks off a to-do from the card', async () => {
    vi.mocked(api.todos.update).mockResolvedValue({ success: true });
    vi.mocked(api.chatTodos.update).mockResolvedValue({ success: true });
    resolveProposal().mockResolvedValue({
      proposal: {
        id: 'g1',
        kind: 'unlock_gaming',
        status: 'accepted',
        data: {},
      },
    });
    renderProposals([
      {
        id: 'g1',
        kind: 'unlock_gaming',
        status: 'pending',
        data: {
          day: '2026-11-11',
          stopAt: null,
          choices: [
            { kind: 'todo', id: 't1', title: 'Dishes' },
            { kind: 'chat_todo', id: 'c1', title: 'Stretch' },
          ],
        },
      },
    ]);
    const unlock = screen.getByRole('button', { name: 'Unlock gaming' });
    expect((unlock as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText('Finish one of these first:')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /Stretch/ }));
    await waitFor(() =>
      expect(api.chatTodos.update).toHaveBeenCalledWith('c1', { done: true })
    );
    expect(api.todos.update).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('Stop playing at'), {
      target: { value: '22:30' },
    });
    expect((unlock as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(unlock);
    await waitFor(() => expect(resolveProposal()).toHaveBeenCalled());
    expect(resolveProposal().mock.calls[0][3]).toMatchObject({
      stopAt: '22:30',
    });
  });

  it('offers another hour without asking for a stop time', () => {
    renderProposals([
      {
        id: 'e1',
        kind: 'extend_gaming',
        status: 'pending',
        data: {
          day: '2026-11-11',
          choices: [{ kind: 'todo', id: 't1', title: 'Dishes' }],
        },
      },
    ]);
    expect(screen.getByText('Another hour?')).toBeTruthy();
    expect(screen.queryByLabelText('Stop playing at')).toBeNull();
    expect(
      screen.getByText('Finish one of these for another hour:')
    ).toBeTruthy();
    const accept = screen.getByRole('button', { name: 'Another hour' });
    expect((accept as HTMLButtonElement).disabled).toBe(false);
  });

  it('shows a to-do finished before asking as already ticked, and unticks it', async () => {
    vi.mocked(api.todos.update).mockResolvedValue({ success: true });
    renderProposals([
      {
        id: 'e1',
        kind: 'extend_gaming',
        status: 'pending',
        data: {
          day: '2026-11-11',
          choices: [
            { kind: 'todo', id: 't1', title: 'Dishes', done: true },
            { kind: 'todo', id: 't2', title: 'Stretch' },
          ],
        },
      },
    ]);
    const dishes = screen.getByRole('button', { name: /Dishes/ });
    expect(dishes.textContent).toContain('☑');
    const stretch = screen.getByRole('button', { name: /Stretch/ });
    expect(stretch.textContent).toContain('☐');
    // A tick is not for good: tapping it again marks the to-do not done.
    fireEvent.click(dishes);
    await waitFor(() =>
      expect(api.todos.update).toHaveBeenCalledWith('t1', { done: false })
    );
    await waitFor(() => expect(dishes.textContent).toContain('☐'));
  });

  it('unticks a habit it ticked', async () => {
    vi.mocked(api.tasks.complete).mockResolvedValue({ success: true });
    vi.mocked(api.tasks.uncomplete).mockResolvedValue({ success: true });
    renderProposals([
      {
        id: 'e1',
        kind: 'extend_gaming',
        status: 'pending',
        data: {
          day: '2026-11-11',
          choices: [{ kind: 'habit', id: 'h1', title: 'Stretch' }],
        },
      },
    ]);
    const stretch = screen.getByRole('button', { name: /Stretch/ });
    fireEvent.click(stretch);
    await waitFor(() => expect(stretch.textContent).toContain('☑'));
    fireEvent.click(stretch);
    await waitFor(() =>
      expect(api.tasks.uncomplete).toHaveBeenCalledWith('h1')
    );
  });

  it('says what the start and extend cards did', () => {
    renderProposals([
      {
        id: 's1',
        kind: 'start_gaming',
        status: 'accepted',
        data: { stopAt: '23:00' },
        result: { stopAt: '23:00' },
      },
      {
        id: 'e1',
        kind: 'extend_gaming',
        status: 'accepted',
        data: {},
        result: { budgetMinutes: 180 },
      },
    ]);
    expect(screen.getByText('Games unlocked · until 23:00')).toBeTruthy();
    expect(screen.getByText('Another hour · 3 h today')).toBeTruthy();
  });

  it('collapses to what happened', () => {
    renderProposals([
      {
        id: 'g1',
        kind: 'unlock_gaming',
        status: 'accepted',
        data: { rating: 4 },
        result: { rating: 4, pausedInference: true },
      },
    ]);
    expect(
      screen.getByText('Games unlocked · today ★★★★ · GPU freed')
    ).toBeTruthy();
  });
});

describe('keep it or let it go', () => {
  const review: DelegateProposalRecord = {
    id: 'r1',
    kind: 'todo_review',
    status: 'pending',
    data: {
      itemKey: 'todo:t1',
      title: 'Clean the garage',
      streak: 3,
      choice: 'drop',
    },
  };

  it('defaults to letting it go and sends the chosen action', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { ...review, status: 'accepted' },
    });
    renderProposals([review]);
    expect(screen.getByText('You keep skipping this')).toBeTruthy();
    expect(screen.getByText('Left undone 3 days running.')).toBeTruthy();
    expect(
      (screen.getByLabelText('Let it go') as HTMLInputElement).checked
    ).toBe(true);

    fireEvent.click(screen.getByLabelText('Break it into small steps'));
    fireEvent.click(screen.getByText('Apply'));
    await waitFor(() =>
      expect(resolveProposal()).toHaveBeenCalledWith(
        'm1',
        'r1',
        'accept',
        expect.objectContaining({ itemKey: 'todo:t1', choice: 'breakdown' })
      )
    );
  });

  it('keeps it when dismissed', async () => {
    resolveProposal().mockResolvedValue({
      proposal: { ...review, status: 'dismissed' },
    });
    renderProposals([review]);
    fireEvent.click(screen.getByText('Keep it'));
    await waitFor(() =>
      expect(resolveProposal().mock.calls[0].slice(0, 3)).toEqual([
        'm1',
        'r1',
        'dismiss',
      ])
    );
  });

  it('collapses to what was done', () => {
    renderProposals([
      {
        ...review,
        status: 'accepted',
        result: { choice: 'breakdown', steps: ['Clear one shelf'] },
      },
      { ...review, id: 'r2', status: 'dismissed' },
    ]);
    expect(
      screen.getByText('Broke “Clean the garage” down: Clear one shelf')
    ).toBeTruthy();
    expect(
      screen.getByText('Keeping “Clean the garage” — suggested less often')
    ).toBeTruthy();
  });

  it('shows why a journal to-do card was offered', () => {
    renderProposals([
      {
        id: 'j1',
        kind: 'todo',
        status: 'pending',
        fromJournal: 'entry1',
        data: {
          title: 'Call the landlord',
          reason: 'need to call the landlord',
        },
      },
    ]);
    expect(screen.getByText('need to call the landlord')).toBeTruthy();
  });
});

describe('the exercise a gaming card costs', () => {
  const guide = {
    id: 'push-up',
    label: 'Push up',
    equipment: 'none',
    muscles: 'Chest, triceps',
    cues: ['Body in one line'],
    ground: 90,
    headR: 5,
    bellR: 3,
    frames: [
      {
        label: 'Start',
        head: [20, 60],
        neck: [26, 62],
        hip: [60, 70],
        knee: [75, 78],
        ankle: [90, 86],
        toe: [94, 90],
        elbow: [28, 75],
        wrist: [28, 90],
      },
    ],
  };
  const item = (over: Record<string, unknown> = {}) =>
    ({
      name: 'push up',
      label: 'Push up',
      target: 10,
      needed: 8,
      done: 0,
      met: false,
      logged: null,
      guide,
      ...over,
    }) as unknown as GamingExerciseItem;
  const card = (items: GamingExerciseItem[]): DelegateProposalRecord => ({
    id: 'g1',
    kind: 'unlock_gaming',
    status: 'pending',
    data: {
      day: '2026-11-11',
      stopAt: null,
      choices: [],
      exercise: { step: 0, day: '2026-11-11', met: false, items },
    },
  });

  it('draws how to do each owed exercise', () => {
    renderProposals([card([item()])]);
    expect(
      screen.getByRole('img', { name: /Push up: start positions/ })
    ).toBeTruthy();
    expect(screen.getByText('Body in one line')).toBeTruthy();
  });

  it('ticking logs the target as asked', async () => {
    vi.mocked(api.gaming.logExercise).mockResolvedValue({
      step: 0,
      met: false,
      items: [item({ done: 10, met: true, logged: 10 })],
    });
    renderProposals([card([item()])]);
    fireEvent.click(screen.getByTestId('gaming-exercise-tick'));
    await waitFor(() =>
      expect(api.gaming.logExercise).toHaveBeenCalledWith('push up', 10, 0)
    );
    await waitFor(() =>
      expect(screen.getByTestId('gaming-exercise-tick').textContent).toContain(
        '☑ Push up 10/10'
      )
    );
    expect(
      (screen.getByLabelText('Reps of Push up') as HTMLInputElement).value
    ).toBe('10');
  });

  it('logs typed reps, saying whether they count', async () => {
    vi.mocked(api.gaming.logExercise).mockResolvedValue({
      step: 0,
      met: false,
      items: [item({ done: 14, met: true, logged: 14 })],
    });
    renderProposals([card([item()])]);
    const reps = screen.getByLabelText('Reps of Push up');
    fireEvent.change(reps, { target: { value: '7' } });
    expect(screen.getByText('1 short — 8 of 10 counts')).toBeTruthy();
    fireEvent.change(reps, { target: { value: '14' } });
    expect(screen.getByText('4 over the target')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Log' }));
    await waitFor(() =>
      expect(api.gaming.logExercise).toHaveBeenCalledWith('push up', 14, 0)
    );
    await waitFor(() =>
      expect(screen.getByText(/Push up 14\/10/)).toBeTruthy()
    );
  });

  it('unticking takes back only what the card logged', async () => {
    vi.mocked(api.gaming.logExercise).mockResolvedValue({
      step: 0,
      met: false,
      items: [item()],
    });
    renderProposals([card([item({ done: 9, met: true, logged: 9 })])]);
    fireEvent.click(screen.getByTestId('gaming-exercise-tick'));
    await waitFor(() =>
      expect(api.gaming.logExercise).toHaveBeenCalledWith('push up', 0, 0)
    );
  });

  it('a tick logs only what the workout log left missing', async () => {
    vi.mocked(api.gaming.logExercise).mockResolvedValue({
      step: 0,
      met: true,
      items: [item({ target: 20, needed: 16, done: 20, met: true, logged: 8 })],
    });
    // 12 already in the workout log, target 20: the tick logs 8, not 20.
    renderProposals([
      card([item({ target: 20, needed: 16, done: 12, met: false })]),
    ]);
    fireEvent.click(screen.getByTestId('gaming-exercise-tick'));
    await waitFor(() =>
      expect(api.gaming.logExercise).toHaveBeenCalledWith('push up', 8, 0)
    );
  });

  it('an open box ticks even when the card logged part of it', async () => {
    vi.mocked(api.gaming.logExercise).mockResolvedValue({
      step: 0,
      met: true,
      items: [item({ done: 10, met: true, logged: 10 })],
    });
    // 3 typed on the card: the box shows ☐, so tapping it ticks (3 + 7 = 10)
    // rather than taking the 3 back.
    renderProposals([card([item({ done: 3, met: false, logged: 3 })])]);
    const tick = screen.getByTestId('gaming-exercise-tick');
    expect(tick.textContent).toContain('☐');
    fireEvent.click(tick);
    await waitFor(() =>
      expect(api.gaming.logExercise).toHaveBeenCalledWith('push up', 10, 0)
    );
  });

  it('cannot untick reps that came from the workout log', () => {
    renderProposals([card([item({ done: 10, met: true, logged: null })])]);
    const tick = screen.getByTestId(
      'gaming-exercise-tick'
    ) as HTMLButtonElement;
    expect(tick.disabled).toBe(true);
  });
});

describe('skip points on a gaming card', () => {
  const card = (
    skips: { left: number; allowance: number } | undefined
  ): DelegateProposalRecord => ({
    id: 'g1',
    kind: 'extend_gaming',
    status: 'pending',
    data: {
      day: '2026-11-11',
      choices: [{ kind: 'todo', id: 't1', title: 'Dishes' }],
      skips,
    },
  });

  it('spends a point on accept and hides what the step would cost', async () => {
    resolveProposal().mockResolvedValue({
      proposal: {
        id: 'g1',
        kind: 'extend_gaming',
        status: 'accepted',
        data: {},
      },
    });
    renderProposals([card({ left: 2, allowance: 3 })]);
    expect(screen.getByText(/2 of 3 skip points left this week/)).toBeTruthy();
    expect(screen.getByText('Dishes')).toBeTruthy();
    fireEvent.click(screen.getByLabelText(/Use a skip point/));
    expect(screen.queryByText('Dishes')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Another hour' }));
    await waitFor(() => expect(resolveProposal()).toHaveBeenCalled());
    expect(resolveProposal().mock.calls[0][3]).toMatchObject({ skip: true });
  });

  it('cannot spend a point when none are left', () => {
    renderProposals([card({ left: 0, allowance: 2 })]);
    const box = screen.getByLabelText(/Use a skip point/) as HTMLInputElement;
    expect(box.disabled).toBe(true);
  });

  it('shows no switch from a server without skip points', () => {
    renderProposals([card(undefined)]);
    expect(screen.queryByLabelText(/Use a skip point/)).toBeNull();
  });
});
