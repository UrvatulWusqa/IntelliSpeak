// The Exercises page (M2-6, spec 6.9): progress counts and optimistic ticks over
// the GET /api/content/coaching body.

export function areaProgress(area) {
  const exercises = area?.exercises ?? [];
  return { done: exercises.filter((e) => e.completed).length, total: exercises.length };
}

export function overallProgress(areas = []) {
  return areas.reduce((sum, area) => {
    const { done, total } = areaProgress(area);
    return { done: sum.done + done, total: sum.total + total };
  }, { done: 0, total: 0 });
}

export const percent = ({ done, total }) => (total ? Math.round((done / total) * 100) : 0);

export const progressLabel = ({ done, total }) => `${done} of ${total} done`;

// Sets one exercise's tick everywhere it appears. Returns the same array when
// nothing changes, so React skips the render.
export function setCompleted(areas, exerciseId, completed) {
  let changed = false;
  const next = areas.map((area) => {
    if (!area.exercises.some((e) => e.id === exerciseId && e.completed !== completed)) return area;
    changed = true;
    return {
      ...area,
      exercises: area.exercises.map((e) => (e.id === exerciseId ? { ...e, completed } : e)),
    };
  });
  return changed ? next : areas;
}

// Puts the area "Get 3 more" returned in place of the old one.
export const replaceArea = (areas, updated) => areas.map((a) => (a.key === updated.key ? updated : a));

// FR2.6.5: offered once every assigned exercise in the area is done.
export function canGetMore(area) {
  const { done, total } = areaProgress(area);
  return Boolean(area?.more_available) && total > 0 && done === total;
}

export const SOURCE_NOTES = {
  profile: 'Focus areas come from your profile for now. After your first analysed session they are based on how you actually spoke.',
  analysis: 'Focus areas come from your latest analysed session, lowest scores first.',
};
