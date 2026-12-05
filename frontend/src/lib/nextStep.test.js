import { describe, expect, it } from 'vitest';
import { pickNextStep } from './nextStep';

const deck = (id, status, updated_at = '2026-12-01T10:00:00Z') => ({ id, title: `Deck ${id}`, status, updated_at });

describe('pickNextStep', () => {
  it('asks a new user to create their first presentation', () => {
    expect(pickNextStep()).toEqual({ kind: 'create', first: true });
  });

  it('shows a script being written before anything else', () => {
    const step = pickNextStep({
      presentations: [deck('a', 'ready'), deck('b', 'generating')],
      focusAreas: [{ area: 'pausing', rank: 1 }],
      exercises: [{ focus_area: 'pausing', completed_at: null }],
    });
    expect(step).toEqual({ kind: 'generating', presentation: deck('b', 'generating') });
  });

  it('picks the newest generating deck', () => {
    const step = pickNextStep({
      presentations: [deck('old', 'generating', '2026-12-01T10:00:00Z'), deck('new', 'generating', '2026-12-02T10:00:00Z')],
    });
    expect(step.presentation.id).toBe('new');
  });

  it('suggests practising the newest ready deck that has no session yet', () => {
    const step = pickNextStep({
      presentations: [
        deck('practised', 'ready', '2026-12-03T10:00:00Z'),
        deck('fresh', 'ready', '2026-12-02T10:00:00Z'),
        deck('older', 'ready', '2026-12-01T10:00:00Z'),
        deck('outline', 'outline', '2026-12-04T10:00:00Z'),
      ],
      sessions: [{ presentation_id: 'practised' }, { presentation_id: null }],
    });
    expect(step).toEqual({ kind: 'practise', presentation: deck('fresh', 'ready', '2026-12-02T10:00:00Z') });
  });

  it('counts exercises left in the highest-ranked focus area that has any', () => {
    const step = pickNextStep({
      presentations: [deck('a', 'ready')],
      sessions: [{ presentation_id: 'a' }],
      focusAreas: [{ area: 'filler_words', rank: 2 }, { area: 'steady_pace', rank: 1 }],
      exercises: [
        { focus_area: 'steady_pace', completed_at: '2026-12-01T10:00:00Z' },
        { focus_area: 'filler_words', completed_at: null },
        { focus_area: 'filler_words', completed_at: null },
        { focus_area: 'filler_words', completed_at: '2026-12-01T10:00:00Z' },
      ],
    });
    expect(step).toEqual({ kind: 'exercises', area: 'filler_words', left: 2 });
  });

  it('ignores exercises from areas that are no longer focus areas', () => {
    const step = pickNextStep({
      presentations: [deck('a', 'outline')],
      focusAreas: [{ area: 'pausing', rank: 1 }],
      exercises: [{ focus_area: 'posture', completed_at: null }],
    });
    expect(step).toEqual({ kind: 'create', first: false });
  });
});
