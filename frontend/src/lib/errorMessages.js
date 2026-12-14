// What the user sees for each API error code (spec 5.3). Wording lives here
// only, so it changes in one place.

import { BRIEF_RULES as R } from './briefRules';

export function formatResetTime(resetsAt) {
  if (!resetsAt) return 'midnight Pacific time';
  return new Date(resetsAt).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

// The brief's rule checks (FR2.2.1), from lib/briefRules.js in the browser or
// the server's 422 with the same codes.
const BRIEF_RULE_MESSAGES = {
  topic_required: 'Enter a topic.',
  topic_too_short: `Enter a topic of at least ${R.topic_min_chars} characters.`,
  topic_needs_words: `Describe your topic in at least ${R.topic_min_words} words.`,
  topic_gibberish: 'This doesn’t look like a topic yet. Describe what your talk is about in a few words.',
  topic_repeats: 'Remove the repeated letters from your topic.',
  topic_unrecognised: 'Use at least one everyday word that says what your talk is about.',
  audience_other_required: 'Describe your audience in a few words.',
  audience_other_length: `Describe your audience in ${R.audience_other_min_chars} to ${R.audience_other_max_chars} characters.`,
  audience_other_invalid: 'Describe your audience in real words, for example hospital staff.',
};

export function briefRuleMessage(code) {
  return BRIEF_RULE_MESSAGES[code];
}

// The AI's verdict on a brief (FR2.2.1), a 200 answer from POST /presentations/outline.
// The server sends the reason; these are used if it doesn't.
const VERDICT_FALLBACK = {
  invalid: 'We couldn’t understand this topic. Please describe what your presentation is about.',
  needs_clarification: 'The AI needs a clearer topic.',
  rejected: 'We can’t make an outline for this topic.',
};

export function verdictMessage({ status, reason } = {}) {
  return reason || VERDICT_FALLBACK[status] || '';
}

// Shown on the brief page when the limit is reached (FR2.8.5): no new outline that day.
export function invalidBriefLimitMessage(limit) {
  return `You’ve sent ${limit ?? 5} briefs that couldn’t be used today, so new outlines are paused until tomorrow.`;
}

const MESSAGES = {
  validation_error: 'Some fields need fixing.',
  ...BRIEF_RULE_MESSAGES,
  // The daily allowance of briefs the server refused (FR2.8.5)
  invalid_brief_limit: ({ limit }) => invalidBriefLimitMessage(limit),
  not_found: 'We couldn’t find that presentation.',
  ai_quota_exceeded: ({ bucket }) => (bucket === 'refine'
    ? 'You’ve used today’s refine messages. They reset at {time}.'
    : 'You’ve used today’s AI generations. They reset at {time}.'),
  ai_busy: 'AI is busy today. Try again after {time}.',
  ai_unavailable: 'The AI didn’t respond. Try again in a minute.',
  ai_bad_output: 'The AI gave an unusable answer. Try again.',
  content_blocked: 'The AI couldn’t help with this topic. Try rewording it.',
  job_in_progress: 'The script is already being written.',
  invalid_state: 'This can’t be done right now.',
  proposal_stale: 'This part of the script has changed. Ask again.',
  service_unavailable: 'IntelliSpeak can’t reach its database right now. Try again in a minute.',
  network_error: 'Could not reach the IntelliSpeak server. Check your connection and try again.',
  // PPTX import (spec 5.3, 6.7)
  file_too_large: 'This file is over 25 MB.',
  file_type_invalid: 'Choose a .pptx file.',
  legacy_ppt: 'Old .ppt files aren’t supported. In PowerPoint, choose File › Save As › .pptx.',
  file_encrypted: 'Remove the password in PowerPoint (File › Info › Protect Presentation) and upload again.',
  file_corrupt: 'This file seems damaged. Open and save it again in PowerPoint.',
  too_many_slides: ({ slide_count: n }) => (n
    ? `This deck has ${n} slides; the limit is 60.`
    : 'This deck has too many slides; the limit is 60.'),
  no_text_found: 'We couldn’t find any text in this deck.',
  conversion_failed: 'We couldn’t convert this .ppt file. Save it as .pptx in PowerPoint and try again.',
  upload_failed: 'The file didn’t finish uploading. Check your connection and try again.',
  // Coaching (spec 6.9)
  no_more_exercises: 'You’ve done every exercise for this area at your level. Nice work.',
  // Script job failures (presentations.job_error, spec 6.3)
  slides_changed: 'The outline changed while the script was being written. Try again.',
  interrupted: 'Writing the script was interrupted. Try again.',
  internal_error: 'Something went wrong on our side. Try again.',
};

const FALLBACK = 'Something went wrong. Try again.';

export function errorMessage(error) {
  const data = error?.data ?? {};
  const entry = MESSAGES[error?.code];
  const template = typeof entry === 'function' ? entry(data) : entry;
  if (!template) return FALLBACK;
  return template.replace('{time}', formatResetTime(data.resets_at));
}

// Field messages from a validation_error, or from a brief that broke a rule
// (each error then has a code), keyed by field name.
export function fieldErrors(error) {
  const list = error?.data?.errors ?? [];
  if (error?.code === 'validation_error') return Object.fromEntries(list.map((e) => [e.field, e.message]));
  if (!BRIEF_RULE_MESSAGES[error?.code]) return {};
  return Object.fromEntries(list.map((e) => [e.field, BRIEF_RULE_MESSAGES[e.code] ?? e.message]));
}

// Why a script job failed: the server's message (job_label), else the code's.
export function jobErrorMessage({ job_label: label, job_error: code } = {}) {
  if (label) return label;
  const entry = MESSAGES[code];
  return typeof entry === 'string' ? entry : FALLBACK;
}
