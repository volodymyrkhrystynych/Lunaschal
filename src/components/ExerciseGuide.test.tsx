// @vitest-environment jsdom
import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { ExerciseFrame, ExerciseGuide } from '../hooks/api';
import { ExerciseDiagram, ExerciseHowTo } from './ExerciseGuide';

const frame = (
  label: string,
  bell: [number, number] | null
): ExerciseFrame => ({
  label,
  head: [50, 20],
  neck: [50, 30],
  hip: [50, 60],
  knee: [50, 80],
  ankle: [50, 90],
  toe: [56, 90],
  elbow: [54, 45],
  wrist: [58, 55],
  leg2: null,
  bell,
});

const guide = (equipment: ExerciseGuide['equipment']): ExerciseGuide => ({
  id: 'goblet-squat',
  label: 'Goblet squat',
  equipment,
  group: 'legs',
  muscles: 'Quads, glutes',
  cues: ['Chest tall.', 'Knees over toes.'],
  frames: [frame('Start', [58, 55]), frame('Down', [60, 60])],
  headR: 5.5,
  bellR: 3.4,
  ground: 92,
});

describe('ExerciseDiagram', () => {
  it('draws the start and the finish, each with its label and dumbbell', () => {
    render(<ExerciseDiagram guide={guide('dumbbells')} />);
    expect(
      screen.getByRole('img', {
        name: 'Goblet squat: start and down positions',
      })
    ).toBeTruthy();
    expect(screen.getByText('Start')).toBeTruthy();
    expect(screen.getByText('Down')).toBeTruthy();
    expect(screen.getAllByTestId('bell')).toHaveLength(2);
  });

  it('draws no dumbbell for a bodyweight pose', () => {
    const g = guide('none');
    g.frames = g.frames.map(f => ({ ...f, bell: null }));
    render(<ExerciseDiagram guide={g} />);
    expect(screen.queryAllByTestId('bell')).toHaveLength(0);
  });
});

describe('ExerciseHowTo', () => {
  it('lists the cues and says what it takes', () => {
    render(<ExerciseHowTo guide={guide('dumbbells')} />);
    expect(screen.getByText('Dumbbells · Quads, glutes')).toBeTruthy();
    expect(
      screen.getByTestId('exercise-cues').querySelectorAll('li')
    ).toHaveLength(2);
  });
});
