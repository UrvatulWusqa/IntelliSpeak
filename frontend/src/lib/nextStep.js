// The dashboard's Next step card (Module 2, spec 8.4): the single most useful
// thing to do now, checked in this order:
//   1. a script is being written       -> show its progress
//   2. a ready deck was never practised -> practise it
//   3. exercises are left in a focus area -> do them
//   4. otherwise                        -> create a presentation

const byNewest = (a, b) => new Date(b.updated_at) - new Date(a.updated_at);

export function pickNextStep({ presentations = [], sessions = [], exercises = [], focusAreas = [] } = {}) {
  const decks = [...presentations].sort(byNewest);

  const generating = decks.find((p) => p.status === 'generating');
  if (generating) return { kind: 'generating', presentation: generating };

  const practised = new Set(sessions.map((s) => s.presentation_id).filter(Boolean));
  const ready = decks.find((p) => p.status === 'ready' && !practised.has(p.id));
  if (ready) return { kind: 'practise', presentation: ready };

  // Only current focus areas count: exercises from areas that dropped out of
  // the top 3 are kept but hidden (spec 6.9).
  for (const { area } of [...focusAreas].sort((a, b) => a.rank - b.rank)) {
    const left = exercises.filter((e) => e.focus_area === area && !e.completed_at).length;
    if (left > 0) return { kind: 'exercises', area, left };
  }

  return { kind: 'create', first: presentations.length === 0 };
}
