import type { ExerciseFrame, ExerciseGuide, ExercisePoint } from '../hooks/api';

const pts = (points: ExercisePoint[]) => points.map(p => p.join(',')).join(' ');

function Figure({
  frame,
  guide,
}: {
  frame: ExerciseFrame;
  guide: ExerciseGuide;
}) {
  const line = {
    fill: 'none',
    strokeWidth: 3.2,
    strokeLinecap: 'round',
    strokeLinejoin: 'round',
  } as const;
  return (
    <>
      <line
        x1={6}
        x2={94}
        y1={guide.ground}
        y2={guide.ground}
        stroke="currentColor"
        strokeOpacity={0.3}
        strokeWidth={1.5}
      />
      {frame.leg2 && (
        <polyline
          {...line}
          stroke="currentColor"
          strokeOpacity={0.4}
          points={pts([
            frame.hip,
            frame.leg2.knee,
            frame.leg2.ankle,
            frame.leg2.toe,
          ])}
        />
      )}
      <polyline
        {...line}
        stroke="currentColor"
        points={pts([frame.neck, frame.hip])}
      />
      <polyline
        {...line}
        stroke="currentColor"
        points={pts([frame.hip, frame.knee, frame.ankle, frame.toe])}
      />
      <polyline
        {...line}
        stroke="var(--color-accent, #4f7cff)"
        points={pts([frame.neck, frame.elbow, frame.wrist])}
      />
      <circle
        cx={frame.head[0]}
        cy={frame.head[1]}
        r={guide.headR}
        fill="none"
        stroke="currentColor"
        strokeWidth={2.6}
      />
      {frame.bell && (
        <circle
          data-testid="bell"
          cx={frame.bell[0]}
          cy={frame.bell[1]}
          r={guide.bellR}
          fill="#d33"
        />
      )}
    </>
  );
}

/** The two poses of an exercise side by side, start then finish. */
export function ExerciseDiagram({ guide }: { guide: ExerciseGuide }) {
  return (
    <svg
      viewBox={`0 0 ${100 * guide.frames.length} 112`}
      role="img"
      aria-label={`${guide.label}: ${guide.frames.map(f => f.label.toLowerCase()).join(' and ')} positions`}
      className="h-24 w-auto shrink-0"
    >
      {guide.frames.map((frame, i) => (
        <g key={frame.label} transform={`translate(${100 * i} 0)`}>
          <Figure frame={frame} guide={guide} />
          <text
            x={50}
            y={109}
            textAnchor="middle"
            fontSize={10}
            fill="currentColor"
            opacity={0.6}
          >
            {frame.label}
          </text>
        </g>
      ))}
    </svg>
  );
}

/** How to do one exercise: the diagram, what it uses and the form cues. */
export function ExerciseHowTo({ guide }: { guide: ExerciseGuide }) {
  return (
    <div className="flex items-start gap-3 rounded border border-[var(--color-border)] p-2">
      <ExerciseDiagram guide={guide} />
      <div className="min-w-0 space-y-1 text-xs">
        <p className="text-[var(--color-text-muted)]">
          {guide.equipment === 'dumbbells' ? 'Dumbbells' : 'No equipment'} ·{' '}
          {guide.muscles}
        </p>
        <ul className="list-disc space-y-0.5 pl-4" data-testid="exercise-cues">
          {guide.cues.map(cue => (
            <li key={cue}>{cue}</li>
          ))}
        </ul>
      </div>
    </div>
  );
}
