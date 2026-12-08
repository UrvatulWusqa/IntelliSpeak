// Pure helpers for the report page (Module 4 spec 2.6, 8.3). Kept free of React
// and Supabase so they can be unit tested.

export const TABS = [
  { key: 'overview', label: 'Overview' },
  { key: 'speech', label: 'Speech & Voice' },
  { key: 'body', label: 'Body Language', module: 5 },
  { key: 'face', label: 'Facial Engagement', module: 6 },
  { key: 'content', label: 'Content & Script', module: 7 },
];
// Speech & Voice opens by default until Module 9 builds the Overview (FR4.6.3).
export const DEFAULT_TAB = 'speech';

export function parseTab(search) {
  const tab = new URLSearchParams(search).get('tab');
  return TABS.some((t) => t.key === tab) ? tab : DEFAULT_TAB;
}

// Sessions the switcher lists and "Reports" can open.
export const FINISHED = new Set(['report_ready', 'partial_results', 'failed']);
export const REPORTABLE = new Set([...FINISHED, 'processing']);

const STATUS = {
  report_ready: { label: 'Complete', tone: 'report_ready' },
  partial_results: { label: 'Partial results', tone: 'partial_results' },
  failed: { label: 'Failed', tone: 'failed' },
  processing: { label: 'Processing', tone: 'processing' },
  pending: { label: 'Uploading', tone: 'pending' },
};

export const reportStatus = (status) => STATUS[status] ?? { label: 'Processing', tone: 'processing' };

export const TYPE_LABEL = { upload: 'Uploaded recording', ai_practice: 'AI-assisted practice', recording: 'Recording' };

// 48 → "00:48", 192.4 → "03:12", 3725 → "1:02:05".
export function formatClock(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${String(m).padStart(2, '0')}:${s}`;
}

// 494.2 → "8 min 14 sec", 60 → "1 min", 42 → "42 sec".
export function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(Number(seconds))) return null;
  const total = Math.round(Number(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  if (!m) return `${s} sec`;
  return s ? `${m} min ${s} sec` : `${m} min`;
}

export function formatDate(iso, locale) {
  if (!iso) return null;
  return new Date(iso).toLocaleDateString(locale, { month: 'long', day: 'numeric', year: 'numeric' });
}

// "Uploaded recording · October 24, 2025 · 8 min 14 sec"
export function sessionMeta(session, locale) {
  return [TYPE_LABEL[session.session_type] ?? 'Session', formatDate(session.created_at, locale),
    formatDuration(session.duration_seconds)].filter(Boolean).join(' · ');
}

const LABEL_CHIP = { measured: 'Measured', estimated: 'Estimated' };
const chipOf = (metric) => LABEL_CHIP[metric?.label] ?? 'Measured';
const num = (metric) => (metric && metric.value != null ? Number(metric.value) : null);
const trim = (n) => String(Math.round(n * 10) / 10);
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

// The five Key metrics cards (M9, with Pace consistency in place of Rhythm).
// A value that couldn't be measured shows a dash and says so.
export function metricCards(metrics = {}) {
  const wpm = num(metrics.avg_wpm);
  const fillers = metrics.fillers_total;
  const total = num(fillers);
  const hesitations = num(metrics.hesitations);
  const pause = num(metrics.longest_pause);
  const pitch = num(metrics.pitch_variation);
  const range = num(metrics.pitch_range);
  const consistency = num(metrics.pace_consistency);
  return [
    { key: 'pace', label: 'Average pace', value: wpm == null ? null : `${Math.round(wpm)} wpm`,
      chip: chipOf(metrics.avg_wpm) },
    { key: 'fillers', label: 'Filler words', value: total == null ? null : `${total} total`, chip: chipOf(fillers),
      detail: total ? `${fillers.definite ?? 0} certain, ${fillers.contextual ?? 0} likely` : null,
      note: hesitations ? { text: `Possible hesitations: ${hesitations}`, chip: chipOf(metrics.hesitations) } : null },
    { key: 'pause', label: 'Longest pause', value: pause == null ? null : `${trim(pause)} sec`,
      chip: chipOf(metrics.longest_pause) },
    { key: 'pitch', label: 'Pitch variation', value: pitch == null ? null : `${Math.round(pitch)} Hz`,
      chip: chipOf(metrics.pitch_variation), detail: range == null ? null : `${trim(range)} semitone range` },
    { key: 'consistency', label: 'Pace consistency', value: consistency == null ? null : `${Math.round(consistency)}%`,
      chip: chipOf(metrics.pace_consistency), detail: 'How evenly your pace held' },
  ];
}

// Why speech results are missing: the result's unavailable_reason, else the
// run's error code (spec 5.3 pipeline errors).
const REASONS = {
  no_speech: 'We couldn’t hear enough speech in this recording to analyse it.',
  audio_too_quiet: 'The audio is too quiet to analyse. Record closer to the microphone and try again.',
  transcription_failed: 'Transcription didn’t finish.',
  model_unavailable: 'The speech model wasn’t available.',
  timeout: 'Analysis took too long and was stopped.',
  internal_error: 'Something went wrong while analysing this recording.',
};
// A retry can't change these: the recording itself is the problem.
export const FINAL_REASONS = new Set(['no_speech', 'audio_too_quiet']);

export const reasonMessage = (code) => REASONS[code] ?? REASONS.internal_error;

// The recording is gone after retention (FR4.7.2) or deletion.
export function mediaGone(session, now = Date.now()) {
  if (!session) return false;
  if (session.media_status === 'deleted') return true;
  return Boolean(session.retention_expires_at) && new Date(session.retention_expires_at).getTime() <= now;
}

export const hasStoredAudio = (session, now = Date.now()) =>
  Boolean(session) && ['audio_ready', 'ready'].includes(session.media_status) && !mediaGone(session, now);

// Retry is offered while the audio is stored, for a finished session whose
// failure a second attempt might fix (spec 5.1, 8.3).
export function canRetry(session, reason, now = Date.now()) {
  return Boolean(session) && ['failed', 'partial_results'].includes(session.status)
    && hasStoredAudio(session, now) && !FINAL_REASONS.has(reason);
}

export const RECORDING_DELETED =
  'This recording was deleted after 14 days. Your scores and report are kept.';

// Audio quality warnings shown above the summary (spec 6.3).
const WARNINGS = {
  clipped: 'Parts of the audio are distorted (too loud), so some measurements may be less accurate.',
  noisy: 'There’s a lot of background noise, so some words or pauses may have been missed.',
  short: 'This recording is short, so the measurements are based on little speech.',
};
export function qualityNotes(quality) {
  if (!quality) return [];
  const notes = (quality.warnings ?? []).map((w) => WARNINGS[w]).filter(Boolean);
  if (quality.confidence === 'low') notes.push('Treat these results as a rough guide.');
  return notes;
}

// Playback starts 2 seconds before the moment, for context (spec 8.3).
export const PLAY_LEAD_S = 2;
export const seekTime = (t) => Math.max(0, (Number(t) || 0) - PLAY_LEAD_S);

// When to fetch a new viewing link: 2 minutes before it expires, never sooner
// than 5 seconds from now (a link that's already old is refreshed almost at once).
export const REFRESH_BEFORE_MS = 120_000;
export function refreshDelay(expiresAt, now = Date.now()) {
  const at = new Date(expiresAt).getTime();
  if (Number.isNaN(at)) return null;
  return Math.max(5_000, at - now - REFRESH_BEFORE_MS);
}

// Bars for the pace chart: heights relative to the fastest, three axis labels.
export function paceBars(segments = [], fastest = null) {
  if (!segments.length) return { bars: [], ticks: [] };
  const max = Math.max(...segments.map((s) => s.wpm || 0)) || 1;
  const start = segments[0].s;
  const end = segments[segments.length - 1].e;
  return {
    bars: segments.map((seg, i) => {
      const range = `${formatClock(seg.s)} to ${formatClock(seg.e)}`;
      return { i, s: seg.s, e: seg.e, wpm: seg.wpm, height: (seg.wpm || 0) / max, fastest: i === fastest, range,
        label: `${range}: ${seg.wpm} wpm${i === fastest ? ' (fastest)' : ''}` };
    }),
    ticks: [start, (start + end) / 2, end].map(formatClock),
  };
}

export const exerciseCount = (n) => `Practise: ${plural(n, 'exercise')}`;
