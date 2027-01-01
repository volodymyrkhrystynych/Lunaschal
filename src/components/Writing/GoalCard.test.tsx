// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api } from '../../hooks/api';
import { GoalCard } from './GoalCard';

const goal = {
  unit: 'minutes' as const,
  amount: 20,
  today: '2026-12-30',
  todayWords: 50,
  todaySeconds: 610,
  streak: 3,
  days: [{ day: '2026-12-30', words: 50, seconds: 610, met: false }],
};

vi.mock('../../hooks/api', () => ({
  api: { writing: { getGoal: vi.fn(), setGoal: vi.fn() } },
}));

describe('GoalCard', () => {
  it('shows today against the goal and saves a new one', async () => {
    vi.mocked(api.writing.getGoal).mockResolvedValue(goal);
    vi.mocked(api.writing.setGoal).mockResolvedValue({
      ...goal,
      unit: 'words',
      amount: 500,
    });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <GoalCard />
      </QueryClientProvider>
    );
    expect(await screen.findByText('10 of 20 minutes today')).toBeTruthy();
    expect(screen.getByText('3-day streak')).toBeTruthy();
    fireEvent.click(screen.getByTitle('Change the writing goal'));
    fireEvent.change(screen.getByLabelText('Goal amount'), {
      target: { value: '500' },
    });
    fireEvent.change(screen.getByLabelText('Goal unit'), {
      target: { value: 'words' },
    });
    fireEvent.click(screen.getByText('Save'));
    await waitFor(() =>
      expect(api.writing.setGoal).toHaveBeenCalledWith('words', 500)
    );
    expect(await screen.findByText('50 of 500 words today')).toBeTruthy();
  });
});
