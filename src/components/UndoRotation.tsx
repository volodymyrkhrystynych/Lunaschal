import { useMutation, useQueryClient } from '@tanstack/react-query';
import { api, type PhotoCollection } from '../hooks/api';

/** One button per photo the app turned on its own (backend/photo_orientation.py). */
export function UndoRotation({
  collection,
  media,
}: {
  collection: PhotoCollection;
  media: { id: string; autoRotation?: number | null }[];
}) {
  const queryClient = useQueryClient();
  const undo = useMutation({
    mutationFn: (id: string) => api.photos.undoRotation(collection, id),
    onSuccess: () => queryClient.invalidateQueries(),
  });
  const rotated = media.filter(m => m.autoRotation);
  if (rotated.length === 0) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs text-[var(--color-text-muted)]">
      {rotated.map((m, i) => (
        <button
          key={m.id}
          type="button"
          onClick={() => undo.mutate(m.id)}
          disabled={undo.isPending}
          className="hover:text-[var(--color-text)] disabled:opacity-50"
        >
          Undo auto-rotate{rotated.length > 1 ? ` (${i + 1})` : ''}
        </button>
      ))}
      {undo.isError && (
        <span className="text-red-400">{(undo.error as Error).message}</span>
      )}
    </div>
  );
}
