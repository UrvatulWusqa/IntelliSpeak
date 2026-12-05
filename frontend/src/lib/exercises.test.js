import { describe, expect, it } from 'vitest';
import {
  areaProgress, canGetMore, overallProgress, percent, progressLabel, replaceArea, setCompleted,
} from './exercises';

const ex = (id, completed = false) => ({ id, title: id, instructions: '', category: 'voice', completed });
const AREAS = [
  { key: 'steady_pace', exercises: [ex('a', true), ex('b'), ex('c')], more_available: true },
  { key: 'filler_words', exercises: [ex('d', true), ex('e'), ex('f')], more_available: true },
  { key: 'confident_openings', exercises: [ex('g'), ex('h'), ex('i')], more_available: false },
];

describe('progress', () => {
  it('counts per area and overall, as in the mockup', () => {
    expect(areaProgress(AREAS[0])).toEqual({ done: 1, total: 3 });
    expect(overallProgress(AREAS)).toEqual({ done: 2, total: 9 });
    expect(progressLabel(overallProgress(AREAS))).toBe('2 of 9 done');
    expect(percent({ done: 2, total: 9 })).toBe(22);
  });

  it('handles nothing assigned', () => {
    expect(overallProgress([])).toEqual({ done: 0, total: 0 });
    expect(percent({ done: 0, total: 0 })).toBe(0);
    expect(areaProgress({ key: 'x', exercises: [] })).toEqual({ done: 0, total: 0 });
  });
});

describe('setCompleted', () => {
  it('ticks and unticks one exercise without touching the others', () => {
    const ticked = setCompleted(AREAS, 'b', true);
    expect(areaProgress(ticked[0])).toEqual({ done: 2, total: 3 });
    expect(ticked[1]).toBe(AREAS[1]);
    expect(AREAS[0].exercises[1].completed).toBe(false);          // not mutated
    expect(areaProgress(setCompleted(ticked, 'b', false)[0])).toEqual({ done: 1, total: 3 });
  });

  it('returns the same array when nothing changes', () => {
    expect(setCompleted(AREAS, 'a', true)).toBe(AREAS);
    expect(setCompleted(AREAS, 'missing', true)).toBe(AREAS);
  });
});

describe('Get 3 more', () => {
  it('is offered only when the area is all done and the catalogue has more', () => {
    expect(canGetMore(AREAS[0])).toBe(false);
    const done = setCompleted(setCompleted(AREAS, 'b', true), 'c', true);
    expect(canGetMore(done[0])).toBe(true);
    const allDone = ['g', 'h', 'i'].reduce((areas, id) => setCompleted(areas, id, true), AREAS);
    expect(canGetMore(allDone[2])).toBe(false);                  // nothing left at this level
    expect(canGetMore({ key: 'x', exercises: [], more_available: true })).toBe(false);
  });

  it('replaces the area with the server copy', () => {
    const updated = { key: 'filler_words', exercises: [ex('d', true), ex('j')], more_available: false };
    const next = replaceArea(AREAS, updated);
    expect(next[1]).toBe(updated);
    expect(next[0]).toBe(AREAS[0]);
  });
});
