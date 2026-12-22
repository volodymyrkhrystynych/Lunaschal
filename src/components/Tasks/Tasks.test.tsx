// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import {
  render,
  fireEvent,
  screen,
  waitFor,
  act,
  within,
} from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ShortcutProvider } from '../../shortcuts/ShortcutProvider';
import { api, DailyTask, TodoItem } from '../../hooks/api';
import { dueInputToUnix } from '../../lib/todos';
import { TasksSection } from './index';
import type { RecorderStatus } from '../../hooks/useRecorder';

// Mock useRecorder so the recording button works in tests.
let recorderState: {
  status: RecorderStatus;
  starting: boolean;
  error: string;
} = {
  status: 'idle',
  starting: false,
  error: '',
};
let deliverTranscript: (text: string) => void = () => {};
const mockStart = vi.fn(() => {
  recorderState.status = 'recording';
  recorderState.starting = false;
});
const mockStop = vi.fn(() => {
  recorderState.status = 'idle';
  recorderState.starting = false;
});
vi.mock('@/hooks/useRecorder', () => ({
  useRecorder: (onTranscript: (text: string) => void) => {
    deliverTranscript = onTranscript;
    // Return a proxy that always reads from the current recorderState
    return new Proxy(
      {
        status: recorderState.status,
        starting: recorderState.starting,
        error: '',
        canTranscribe: true,
        start: mockStart,
        stop: mockStop,
      },
      {
        get(target, prop) {
          if (prop === 'status') return recorderState.status;
          if (prop === 'starting') return recorderState.starting;
          if (prop === 'error') return recorderState.error;
          return target[prop as keyof typeof target];
        },
      }
    );
  },
}));

vi.mock('../../hooks/api', () => ({
  api: {
    shortcuts: { get: vi.fn().mockResolvedValue({ bindings: {} }) },
    settings: { get: vi.fn().mockResolvedValue({}) },
    tasks: {
      list: vi.fn().mockResolvedValue([]),
      create: vi.fn().mockResolvedValue({ id: 'nd' }),
      update: vi.fn().mockResolvedValue({ success: true }),
      reorder: vi.fn().mockResolvedValue({ success: true }),
      remove: vi.fn().mockResolvedValue({ success: true }),
      complete: vi.fn().mockResolvedValue({ success: true }),
      uncomplete: vi.fn().mockResolvedValue({ success: true }),
      setGamingRequired: vi.fn().mockResolvedValue({ success: true }),
      setNoGaming: vi.fn().mockResolvedValue({ success: true }),
    },
    todos: {
      list: vi.fn().mockResolvedValue([]),
      create: vi.fn().mockResolvedValue({ id: 'nt' }),
      transcribe: vi.fn().mockResolvedValue({ id: 'nt' }),
      update: vi.fn().mockResolvedValue({ success: true }),
      remove: vi.fn().mockResolvedValue({ success: true }),
    },
  },
}));

const dailyTask = (id: string, title: string, position: number): DailyTask => ({
  id,
  title,
  position,
  done: false,
  createdAt: '',
  updatedAt: '',
});

// `list` is a bare string so a fixture can carry the retired 'chores' value.
const todo = (
  id: string,
  title: string,
  list: string,
  extra: Partial<TodoItem> = {}
): TodoItem => ({
  id,
  title,
  done: false,
  completedAt: null,
  list: list as TodoItem['list'],
  notes: null,
  due: null,
  repeatInterval: null,
  repeatUnit: null,
  priority: 3,
  createdAt: '',
  updatedAt: '',
  ...extra,
});

const fixtures = {
  tasks: [dailyTask('d1', 'Morning pages', 1), dailyTask('d2', 'Stretch', 2)],
  todos: [
    todo('t1', 'Fix the bike', 'todo', {
      notes: 'rear brake pads are worn down',
      due: '2020-01-05T12:00:00+00:00', // long past → overdue
    }),
    todo('t2', 'Water plants', 'todo', {
      repeatInterval: 2,
      repeatUnit: 'week',
    }),
    todo('c1', 'Clean the sink', 'chores'), // retired list, migrated server-side
    todo('a1', 'Learn accordion', 'archive'),
  ],
};

beforeEach(() => {
  vi.clearAllMocks();
  Element.prototype.scrollIntoView = vi.fn();
  vi.mocked(api.tasks.list).mockResolvedValue(fixtures.tasks);
  vi.mocked(api.todos.list).mockResolvedValue(fixtures.todos);
});

function renderTasks() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <ShortcutProvider currentView="lifestyle" onViewChange={() => {}}>
        <TasksSection />
      </ShortcutProvider>
    </QueryClientProvider>
  );
}

const key = (code: string) => fireEvent.keyDown(window, { code });

describe('list rendering and switching', () => {
  it('shows daily tasks and only the To-Do list by default', async () => {
    renderTasks();
    expect(await screen.findByText('Morning pages')).not.toBeNull();
    expect(await screen.findByText('Fix the bike')).not.toBeNull();
    expect(screen.queryByText('Learn accordion')).toBeNull();
  });

  it('shows a row from the retired chores list among the to-dos', async () => {
    // The rows were folded into 'todo' by the migration, but one queued offline
    // against the old build still arrives naming it — it must not go invisible.
    renderTasks();
    expect(await screen.findByText('Clean the sink')).not.toBeNull();
  });

  it('switches the visible list when a pill is clicked', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    fireEvent.click(screen.getByRole('button', { name: /Archive/ }));
    expect(await screen.findByText('Learn accordion')).not.toBeNull();
    expect(screen.queryByText('Fix the bike')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: /To-Do/ }));
    expect(await screen.findByText('Fix the bike')).not.toBeNull();
  });

  it('renders due, repeat, and truncated notes on rows', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    const notes = screen.getByText('rear brake pads are worn down');
    expect(notes.className).toContain('truncate');
    expect(screen.getByText(/Jan 5, 2020/).className).toContain('text-red-400');
    expect(screen.getByText(/every 2 weeks/)).not.toBeNull();
  });
});

describe('estimates', () => {
  it('shows how long a to-do takes and edits it on the selected row', async () => {
    vi.mocked(api.todos.list).mockResolvedValue([
      todo('e1', 'File taxes', 'todo', {
        estMinutes: 30,
        important: 1,
        assessmentSource: 'ai',
      }),
      todo('e2', 'Alphabetise spices', 'todo', {
        estMinutes: 15,
        important: 0,
        assessmentSource: 'user',
      }),
    ]);
    renderTasks();
    await screen.findByText('File taxes');
    expect(screen.getByText('~30 m')).not.toBeNull();
    expect(screen.getByText('not important')).not.toBeNull();
    // The first click moves focus into the To-Do section, which clears the
    // selection (index.tsx's effect); the second selects the row.
    fireEvent.click(document.getElementById('todo-row-e1')!);
    fireEvent.click(document.getElementById('todo-row-e1')!);
    fireEvent.change(await screen.findByLabelText('Takes about'), {
      target: { value: '60' },
    });
    await waitFor(() =>
      expect(api.todos.update).toHaveBeenCalledWith('e1', { estMinutes: 60 })
    );
    fireEvent.click(document.getElementById('todo-row-e2')!);
    fireEvent.click(await screen.findByText('Let the assistant estimate'));
    await waitFor(() =>
      expect(api.todos.update).toHaveBeenCalledWith('e2', { reassess: true })
    );
  });
});

describe('habit streaks', () => {
  it('shows the running streak and the week as dots', async () => {
    vi.mocked(api.tasks.list).mockResolvedValue([
      {
        ...dailyTask('d1', 'Morning pages', 1),
        streak: 3,
        longestStreak: 9,
        history: ['2000-01-01'], // outside any week ending today
      },
      dailyTask('d2', 'Stretch', 2),
    ]);
    renderTasks();
    await screen.findByText('Morning pages');
    expect(screen.getByText('🔥 3')).not.toBeNull();
    expect(screen.getByTitle('Longest streak: 9 days')).not.toBeNull();
    // Seven days per habit, none of them ticked this week.
    expect(screen.getAllByTestId('habit-day')).toHaveLength(14);
    expect(screen.queryAllByTestId('habit-day-done')).toHaveLength(0);
  });
});

describe('required before gaming', () => {
  it('shows the flag on each habit and saves a change', async () => {
    vi.mocked(api.tasks.list).mockResolvedValue([
      { ...dailyTask('d1', 'Morning pages', 1), gamingRequired: true },
      dailyTask('d2', 'Stretch', 2),
    ]);
    renderTasks();
    const pages = (await screen.findByLabelText(
      'Required before gaming: Morning pages'
    )) as HTMLInputElement;
    const stretch = screen.getByLabelText(
      'Required before gaming: Stretch'
    ) as HTMLInputElement;
    expect(pages.checked).toBe(true);
    expect(stretch.checked).toBe(false);
    fireEvent.click(stretch);
    await waitFor(() =>
      expect(api.tasks.setGamingRequired).toHaveBeenCalledWith('d2', true)
    );
  });
});

describe('can unlock gaming', () => {
  it('shows what each habit can do and saves a change', async () => {
    vi.mocked(api.tasks.list).mockResolvedValue([
      { ...dailyTask('d1', 'In bed by ten', 1), noGaming: true },
      dailyTask('d2', 'Stretch', 2),
    ]);
    renderTasks();
    const bed = (await screen.findByLabelText(
      'Can unlock gaming: In bed by ten'
    )) as HTMLInputElement;
    const stretch = screen.getByLabelText(
      'Can unlock gaming: Stretch'
    ) as HTMLInputElement;
    expect(bed.checked).toBe(false);
    expect(stretch.checked).toBe(true);
    fireEvent.click(stretch);
    await waitFor(() =>
      expect(api.tasks.setNoGaming).toHaveBeenCalledWith('d2', true)
    );
  });
});

describe('level-1 section selection', () => {
  it('moves the highlight from Daily through the list pills with S', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD'); // level 0 → 1, Daily focused
    expect(screen.getByText('Habits').className).toContain('ring-1');

    key('KeyS'); // → To-Do
    expect(screen.getByText('Habits').className).not.toContain('ring-1');
    expect(screen.getByRole('button', { name: /To-Do/ }).className).toContain(
      'ring-1'
    );

    key('KeyS'); // → Archive (also switches the visible list)
    expect(screen.getByRole('button', { name: /Archive/ }).className).toContain(
      'ring-1'
    );
    expect(await screen.findByText('Learn accordion')).not.toBeNull();
  });
});

describe('todo creation', () => {
  it('drilling into To-Do opens the form with the title focused and Ctrl+Enter creates', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS'); // To-Do selected at level 1
    key('KeyD'); // drill in → create form

    const title = screen.getByPlaceholderText('Title…');
    expect(document.activeElement).toBe(title);

    fireEvent.change(title, { target: { value: 'Descale kettle' } });
    fireEvent.keyDown(title, { key: 'Enter', ctrlKey: true });

    await waitFor(() => expect(api.todos.create).toHaveBeenCalled());
    expect(vi.mocked(api.todos.create).mock.calls[0][0]).toEqual({
      // Client-generated ULID for idempotent offline replay.
      id: expect.any(String),
      title: 'Descale kettle',
      list: 'todo',
      notes: undefined,
      due: null,
      repeatInterval: undefined,
      repeatUnit: undefined,
      priority: 3,
    });
  });

  it('cycles through all six fields with Tab and back with Shift+Tab', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS'); // To-Do
    key('KeyD'); // open form

    const title = screen.getByPlaceholderText('Title…');
    const notes = screen.getByPlaceholderText('More information…');
    expect(document.activeElement).toBe(title);

    fireEvent.keyDown(title, { key: 'Tab' });
    expect(document.activeElement).toBe(notes);
    fireEvent.keyDown(notes, { key: 'Tab' });
    const dueInput = document.activeElement as HTMLInputElement;
    expect(dueInput.type).toBe('date');
    fireEvent.keyDown(dueInput, { key: 'Tab' });
    const repeatN = document.activeElement as HTMLInputElement;
    expect(repeatN.type).toBe('number');
    fireEvent.keyDown(repeatN, { key: 'Tab' });
    const unit = document.activeElement as HTMLSelectElement;
    expect(unit.tagName).toBe('SELECT');
    expect(unit.value).toBe('week');
    fireEvent.keyDown(unit, { key: 'Tab' });
    const priority = document.activeElement as HTMLSelectElement;
    expect(priority.tagName).toBe('SELECT');
    expect(priority.value).toBe('3');
    fireEvent.keyDown(priority, { key: 'Tab' }); // wraps around
    expect(document.activeElement).toBe(title);

    fireEvent.keyDown(title, { key: 'Tab', shiftKey: true });
    expect(document.activeElement).toBe(priority);
  });

  it('submits the full payload with Ctrl+Enter from a non-title field', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS');
    key('KeyD');

    const title = screen.getByPlaceholderText('Title…');
    const notes = screen.getByPlaceholderText('More information…');
    fireEvent.change(title, { target: { value: 'Renew passport' } });
    fireEvent.change(notes, { target: { value: 'photos first' } });
    fireEvent.keyDown(title, { key: 'Tab' });
    fireEvent.keyDown(notes, { key: 'Tab' });
    const dueInput = document.activeElement as HTMLInputElement;
    fireEvent.change(dueInput, { target: { value: '2026-07-25' } });
    fireEvent.keyDown(dueInput, { key: 'Tab' });
    const repeatN = document.activeElement as HTMLInputElement;
    fireEvent.change(repeatN, { target: { value: '3' } });
    fireEvent.keyDown(repeatN, { key: 'Enter', ctrlKey: true });

    await waitFor(() => expect(api.todos.create).toHaveBeenCalled());
    expect(vi.mocked(api.todos.create).mock.calls[0][0]).toEqual({
      // Client-generated ULID for idempotent offline replay.
      id: expect.any(String),
      title: 'Renew passport',
      list: 'todo',
      notes: 'photos first',
      due: dueInputToUnix('2026-07-25'),
      repeatInterval: 3,
      repeatUnit: 'week',
      priority: 3,
    });
  });

  it('Escape leaves the form into item navigation; S steps and expands notes', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS'); // To-Do
    key('KeyD'); // open form
    const title = screen.getByPlaceholderText('Title…');
    fireEvent.keyDown(title, { key: 'Escape' });

    expect(screen.queryByPlaceholderText('Title…')).toBeNull();
    const first = document.getElementById('todo-row-t1')!;
    expect(first.className).toContain('ring-1');
    // Selected row's notes are expanded, not truncated
    const notes = screen.getByText('rear brake pads are worn down');
    expect(notes.className).not.toContain('truncate');

    key('KeyS');
    expect(first.className).not.toContain('ring-1');
    expect(document.getElementById('todo-row-t2')!.className).toContain(
      'ring-1'
    );
    expect(notes.className).toContain('truncate');
  });

  it('drilling into Archive enters item navigation without a form', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS');
    key('KeyS'); // Archive
    await screen.findByText('Learn accordion');
    key('KeyD');

    expect(screen.queryByPlaceholderText('Title…')).toBeNull();
    expect(document.getElementById('todo-row-a1')!.className).toContain(
      'ring-1'
    );
  });
});

describe('Q moves between To-Do and Archive', () => {
  it('archives a selected todo and un-archives from the Archive list', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS'); // To-Do
    key('KeyD'); // form
    fireEvent.keyDown(screen.getByPlaceholderText('Title…'), {
      key: 'Escape',
    });
    key('KeyQ');
    await waitFor(() =>
      expect(api.todos.update).toHaveBeenCalledWith('t1', { list: 'archive' })
    );

    key('KeyA'); // back to level 1
    key('KeyS'); // Archive
    await screen.findByText('Learn accordion');
    key('KeyD');
    key('KeyQ');
    await waitFor(() =>
      expect(api.todos.update).toHaveBeenCalledWith('a1', { list: 'todo' })
    );
  });

  it('does nothing on a daily task', async () => {
    renderTasks();
    await screen.findByText('Morning pages');

    key('KeyD'); // Daily at level 1
    key('KeyD'); // item nav
    key('KeyQ');
    expect(api.todos.update).not.toHaveBeenCalled();
  });
});

describe('delete protection', () => {
  // Row queries are scoped, because "is the ✕ showing" has to be asked of each
  // list separately — the point of the toggle is that it answers for both.
  const rowDelete = (id: string) =>
    within(document.getElementById(`todo-row-${id}`)!).queryByTitle('Delete');

  it('hides the delete buttons on both lists until the toggle is pressed', async () => {
    // Same contract as the workout log and the journal: an ✕ on every row sat
    // one mis-tap from destroying an item, beside its own click targets.
    renderTasks();
    await screen.findByText('Fix the bike');
    expect(rowDelete('t1')).toBeNull();
    expect(rowDelete('d1')).toBeNull();

    fireEvent.click(screen.getByTitle('Show delete buttons'));
    expect(rowDelete('t1')).not.toBeNull();
    expect(rowDelete('d1')).not.toBeNull();

    fireEvent.click(screen.getByTitle('Hide delete buttons'));
    expect(rowDelete('t1')).toBeNull();
    expect(rowDelete('d1')).toBeNull();
  });

  it('has one toggle for the card, not one per list', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');
    expect(screen.getAllByTitle('Show delete buttons')).toHaveLength(1);
  });

  it('deletes only once shown, and never on its own', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');
    expect(api.todos.remove).not.toHaveBeenCalled();
    expect(api.tasks.remove).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTitle('Show delete buttons'));
    fireEvent.click(rowDelete('t1')!);
    await waitFor(() => expect(api.todos.remove).toHaveBeenCalledWith('t1'));

    fireEvent.click(rowDelete('d1')!);
    await waitFor(() => expect(api.tasks.remove).toHaveBeenCalledWith('d1'));
  });

  it('offers no toggle when both lists are empty', async () => {
    vi.mocked(api.todos.list).mockResolvedValue([]);
    vi.mocked(api.tasks.list).mockResolvedValue([]);
    renderTasks();
    await screen.findByText('Nothing on the list.');
    expect(screen.queryByTitle('Show delete buttons')).toBeNull();
  });

  it('still offers the toggle when only one list has rows', async () => {
    vi.mocked(api.todos.list).mockResolvedValue([]);
    renderTasks();
    await screen.findByText('Morning pages');
    expect(screen.getByTitle('Show delete buttons')).not.toBeNull();
  });
});

describe('voice-to-do transcribe button', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    recorderState.error = '';
  });

  it('creates the to-do from the words with a minted id and refreshes the list', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');
    const listCalls = vi.mocked(api.todos.list).mock.calls.length;

    await act(async () => deliverTranscript('buy milk tomorrow'));

    expect(api.todos.transcribe).toHaveBeenCalledOnce();
    const [text, id] = vi.mocked(api.todos.transcribe).mock.calls[0];
    expect(text).toBe('buy milk tomorrow');
    expect(id).toMatch(/^[0-9A-HJKMNP-TV-Z]{26}$/);
    await waitFor(() =>
      expect(vi.mocked(api.todos.list).mock.calls.length).toBeGreaterThan(
        listCalls
      )
    );
  });

  it('shows why a spoken to-do was not created', async () => {
    vi.mocked(api.todos.transcribe).mockRejectedValueOnce(
      new Error('title required')
    );
    renderTasks();
    await screen.findByText('Fix the bike');

    await act(async () => deliverTranscript('mumble'));

    expect((await screen.findByRole('alert')).textContent).toContain(
      'title required'
    );
  });

  it('shows a recorder error, such as a denied microphone', async () => {
    recorderState.error = 'Microphone access denied';
    renderTasks();
    expect((await screen.findByRole('alert')).textContent).toContain(
      'Microphone access denied'
    );
  });

  it('renders the recording button next to the add-to-do button', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    const addBtn = screen.getByRole('button', { name: /Add to-do/ });
    expect(addBtn).not.toBeNull();

    // The recording button is a sibling in the same flex container
    const micBtn = screen.getByRole('button', { name: /Dictate/ });
    expect(micBtn).not.toBeNull();
  });

  it('calls start then stop on the recorder when clicking the mic button', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    const micBtn = screen.getByRole<HTMLButtonElement>('button', {
      name: /Dictate/,
    });
    // Button should not be disabled
    expect(micBtn.disabled).toBe(false);
    // First click starts recording
    fireEvent.click(micBtn);
    expect(mockStart).toHaveBeenCalledOnce();
    expect(mockStop).not.toHaveBeenCalled();

    // Second click stops recording
    fireEvent.click(micBtn);
    expect(mockStop).toHaveBeenCalledOnce();
  });

  it('does not show the transcribe button in the Archive list', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    fireEvent.click(screen.getByRole('button', { name: /Archive/ }));
    await screen.findByText('Learn accordion');

    expect(screen.queryByRole('button', { name: /Dictate/ })).toBeNull();
  });
});

describe('E toggles completion', () => {
  it('completes the selected daily task', async () => {
    renderTasks();
    await screen.findByText('Morning pages');

    key('KeyD'); // Daily focused at level 1
    key('KeyD'); // item nav
    expect(document.getElementById('todo-row-d1')!.className).toContain(
      'ring-1'
    );
    key('KeyE');
    await waitFor(() => expect(api.tasks.complete).toHaveBeenCalledWith('d1'));
  });

  it('marks the selected todo done', async () => {
    renderTasks();
    await screen.findByText('Fix the bike');

    key('KeyD');
    key('KeyS');
    key('KeyD');
    fireEvent.keyDown(screen.getByPlaceholderText('Title…'), {
      key: 'Escape',
    });
    key('KeyE');
    await waitFor(() =>
      expect(api.todos.update).toHaveBeenCalledWith('t1', { done: true })
    );
  });
});
