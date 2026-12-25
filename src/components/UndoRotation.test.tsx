// @vitest-environment jsdom
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { api } from '../hooks/api';
import { UndoRotation } from './UndoRotation';

const show = (media: { id: string; autoRotation?: number | null }[]) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      <UndoRotation collection="food" media={media} />
    </QueryClientProvider>
  );

describe('UndoRotation', () => {
  it('offers nothing for photos the app left alone', () => {
    show([{ id: 'a', autoRotation: 0 }, { id: 'b' }]);
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('undoes the rotated one', async () => {
    const undo = vi.spyOn(api.photos, 'undoRotation').mockResolvedValue({});
    show([{ id: 'a' }, { id: 'b', autoRotation: 3 }]);
    fireEvent.click(screen.getByText('Undo auto-rotate'));
    await waitFor(() => expect(undo).toHaveBeenCalledWith('food', 'b'));
  });
});
