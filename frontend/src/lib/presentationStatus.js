// Status badge and where opening a presentation goes (spec 6.11).

export const PRESENTATION_STATUS = {
  outline: { label: 'Outline only', tone: 'neutral', page: 'outline' },
  generating: { label: 'Writing script…', tone: 'info', page: 'outline' },
  failed: { label: 'Script failed', tone: 'danger', page: 'outline' },
  needs_script: { label: 'Needs a script', tone: 'warning', page: 'editor' },
  ready: { label: 'Ready to practise', tone: 'success', page: 'editor' },
};

export function statusInfo(status) {
  return PRESENTATION_STATUS[status] ?? { label: status, tone: 'neutral', page: 'editor' };
}

// Which page a presentation opens on. Imported decks have no outline step, so
// they stay in the editor while their script is written or after it failed.
export function presentationPage({ status, source }) {
  return source === 'import' ? 'editor' : statusInfo(status).page;
}

export function presentationPath(presentation) {
  const { id } = presentation;
  return presentationPage(presentation) === 'outline' ? `/presentations/${id}/outline` : `/presentations/${id}`;
}

// "8 slides · 6 min · AI generated". Minutes come from the script once there is
// one, otherwise from the target length; imports without either show none.
export function presentationMeta({ slide_count: slides, est_seconds: seconds, duration_min: target, source }) {
  const minutes = seconds > 0 ? Math.max(1, Math.round(seconds / 60)) : target;
  return [
    `${slides} ${slides === 1 ? 'slide' : 'slides'}`,
    minutes ? `${minutes} min` : null,
    source === 'import' ? 'Imported' : 'AI generated',
  ].filter(Boolean).join(' · ');
}

export function matchesSearch(presentation, query) {
  const q = query.trim().toLowerCase();
  return !q || presentation.title.toLowerCase().includes(q);
}
