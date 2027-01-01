export function TextSizeButtons({
  onStep,
}: {
  onStep: (delta: number) => void;
}) {
  return (
    <span className="flex gap-1">
      {[-1, 1].map(step => (
        <button
          key={step}
          type="button"
          onClick={() => onStep(step)}
          aria-label={step < 0 ? 'Smaller text' : 'Larger text'}
          className="px-1.5 rounded border border-white/20 hover:text-[var(--color-text)]"
        >
          {step < 0 ? 'A−' : 'A+'}
        </button>
      ))}
    </span>
  );
}
