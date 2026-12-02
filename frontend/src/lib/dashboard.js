// Pure helpers for the Dashboard (FR2.8 to FR2.14). Kept free of React and
// Supabase so they can be unit tested.

const DAY = 86_400_000;

export const PERIODS = [
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
  { value: '90', label: 'Last 90 days' },
  { value: 'all', label: 'All time' },
];

export const SKILLS = [
  { module: 'speech', label: 'Speech & vocal delivery' },
  { module: 'body_language', label: 'Body language & movement' },
  { module: 'facial', label: 'Facial & visual attention' },
  { module: 'content', label: 'Content relevance' },
];

export const COMPLETED = new Set(['report_ready', 'partial_results']);
export const ACTIVE = new Set(['processing']);

export const STATUS_LABEL = {
  pending: 'Pending',
  recording: 'Recording',
  processing: 'Processing',
  partial_results: 'Partial results',
  report_ready: 'Report ready',
  failed: 'Failed',
};

export const TYPE_LABEL = { ai_practice: 'AI Practice', recording: 'Recording', upload: 'Upload' };

const time = (s) => new Date(s.created_at).getTime();
const round1 = (n) => Math.round(n * 10) / 10;

// A valid full report: the only kind that counts toward scores (FR2.8, FR13.1).
export const hasValidScore = (s) => s.status === 'report_ready' && s.overall_score != null;

function windowOf(sessions, from, to) {
  return sessions.filter((s) => time(s) >= from && time(s) < to);
}

function stats(sessions) {
  const completed = sessions.filter((s) => COMPLETED.has(s.status));
  const scored = sessions.filter(hasValidScore);
  return {
    total: completed.length,
    avgScore: scored.length ? Math.round(scored.reduce((a, s) => a + Number(s.overall_score), 0) / scored.length) : null,
    practiceSeconds: completed.reduce((a, s) => a + (s.duration_seconds || 0), 0),
  };
}

// FR2.8 + FR2.9: totals for the chosen period, and the change compared with the
// period just before it. "all" has no earlier period to compare with.
export function summarize(sessions, period, now = Date.now()) {
  if (period === 'all') {
    return { current: stats(sessions), change: null };
  }
  const days = Number(period);
  const current = stats(windowOf(sessions, now - days * DAY, now + 1));
  const previous = stats(windowOf(sessions, now - 2 * days * DAY, now - days * DAY));
  return {
    current,
    change: {
      total: current.total - previous.total,
      avgScore: current.avgScore != null && previous.avgScore != null ? current.avgScore - previous.avgScore : null,
      practiceSeconds: current.practiceSeconds - previous.practiceSeconds,
    },
  };
}

export function inPeriod(sessions, period, now = Date.now()) {
  if (period === 'all') return sessions;
  return windowOf(sessions, now - Number(period) * DAY, now + 1);
}

// Newest first.
export function byNewest(sessions) {
  return [...sessions].sort((a, b) => time(b) - time(a));
}

// FR2.10: category scores from the latest completed analysis in the period.
export function skillBreakdown(sessions, resultsBySession) {
  const latest = byNewest(sessions).find((s) => COMPLETED.has(s.status) && resultsBySession[s.id]);
  if (!latest) return null;
  const results = resultsBySession[latest.id];
  return {
    session: latest,
    scores: SKILLS.map((k) => ({ ...k, score: results[k.module] ?? null })),
  };
}

// FR2.12: compare the latest valid report with the ones before it.
export function coachingInsight(sessions, resultsBySession = {}) {
  const reports = byNewest(sessions).filter(hasValidScore);
  if (reports.length < 2) return null;
  const [latest, ...earlier] = reports;
  const previous = earlier.slice(0, 5);

  // Prefer the category that moved the most, when category scores exist.
  const latestResults = resultsBySession[latest.id];
  let best = null;
  if (latestResults) {
    for (const skill of SKILLS) {
      const now = latestResults[skill.module];
      const before = previous.map((s) => resultsBySession[s.id]?.[skill.module]).filter((v) => v != null);
      if (now == null || !before.length) continue;
      const delta = Math.round(now - before.reduce((a, v) => a + v, 0) / before.length);
      if (!best || Math.abs(delta) > Math.abs(best.delta)) best = { skill, delta };
    }
  }
  if (best && best.delta !== 0) {
    const label = best.skill.label.toLowerCase();
    return best.delta > 0
      ? { tone: 'up', title: `Your ${label} is improving.`, text: `Up ${best.delta} points on your recent average in “${latest.title}”.` }
      : { tone: 'down', title: `Your ${label} needs attention.`, text: `Down ${-best.delta} points on your recent average in “${latest.title}”. Try a related exercise.` };
  }

  const avg = previous.reduce((a, s) => a + Number(s.overall_score), 0) / previous.length;
  const delta = Math.round(Number(latest.overall_score) - avg);
  if (delta > 0) return { tone: 'up', title: 'You are improving.', text: `Your latest score is ${delta} points above your recent average.` };
  if (delta < 0) return { tone: 'down', title: 'Your latest session dipped.', text: `It scored ${-delta} points below your recent average. Review its priority improvements.` };
  return { tone: 'steady', title: 'You are holding steady.', text: 'Your latest score matches your recent average.' };
}

// FR2.13: the newest report that became ready in the last 24 hours.
export function reportReadyNotice(sessions, now = Date.now()) {
  return (
    [...sessions]
      .filter((s) => s.status === 'report_ready' && s.report_completed_at)
      .sort((a, b) => new Date(b.report_completed_at) - new Date(a.report_completed_at))
      .find((s) => now - new Date(s.report_completed_at).getTime() < DAY) ?? null
  );
}

export function relativeTime(date, now = Date.now()) {
  const diff = Math.max(0, now - new Date(date).getTime());
  const mins = Math.round(diff / 60_000);
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} minute${mins === 1 ? '' : 's'} ago`;
  const hours = Math.round(mins / 60);
  if (hours < 24) return `${hours} hour${hours === 1 ? '' : 's'} ago`;
  const days = Math.round(hours / 24);
  return `${days} day${days === 1 ? '' : 's'} ago`;
}

export function formatPracticeTime(seconds) {
  if (!seconds) return { value: '0', unit: 'min' };
  if (seconds < 3600) return { value: String(Math.max(1, Math.round(seconds / 60))), unit: 'min' };
  return { value: String(round1(seconds / 3600)), unit: 'hrs' };
}

export function formatChange(value, unit = '') {
  if (value == null) return null;
  if (value === 0) return 'No change';
  return `${value > 0 ? '+' : '−'}${Math.abs(value)}${unit}`;
}
