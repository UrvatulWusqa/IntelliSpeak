// The brief form (M2-2): options and checks that mirror OutlineRequest in
// backend/app/schemas/content.py and spec 5.2. The topic and custom audience
// rules (FR2.2.1) are in briefRules.js, a copy of the server's.

import { BRIEF_RULES, checkBrief } from './briefRules';
import { briefRuleMessage } from './errorMessages';

export const AUDIENCE_OPTIONS = [
  { value: 'classmates', label: 'Classmates' },
  { value: 'teachers', label: 'Teachers or examiners' },
  { value: 'panel', label: 'Evaluation panel' },
  { value: 'investors', label: 'Investors or judges' },
  { value: 'public', label: 'General public' },
  { value: 'other', label: 'Other (type your own)' },
];
export const GOALS = [
  { value: 'inform', label: 'Inform' },
  { value: 'persuade', label: 'Persuade' },
  { value: 'teach', label: 'Teach' },
  { value: 'pitch', label: 'Pitch' },
];
export const TONES = [
  { value: 'conversational', label: 'Conversational' },
  { value: 'formal', label: 'Formal' },
  { value: 'inspiring', label: 'Inspiring' },
];
// The talk lengths a new outline can have, in minutes (FR2.2.1); the server allows the same.
export const DURATION_OPTIONS = [2, 5, 8, 10].map((m) => ({ value: String(m), label: `${m} mins` }));
export const INITIAL_BRIEF = {
  topic: '', audience: 'classmates', audience_other: '', duration_min: '8', goal: 'inform',
  tone: 'conversational', theme: 'indigo', notes: '',
};

// Same rules and limits as the server (spec 5.2, FR2.2.1), checked as the
// user types; a brief with any error here is not sent.
export function validateBrief(form) {
  const errors = Object.fromEntries(checkBrief(form).map((e) => [e.field, briefRuleMessage(e.code)]));
  if (!errors.topic && [...form.topic.trim()].length > BRIEF_RULES.topic_max_chars) {
    errors.topic = 'Keep the topic under 200 characters.';
  }
  if (!DURATION_OPTIONS.some((o) => o.value === String(form.duration_min))) errors.duration_min = 'Choose a length.';
  if (!form.goal) errors.goal = 'Choose a goal.';
  if (form.notes.trim().length > BRIEF_RULES.notes_max_chars) errors.notes = 'Keep this under 1,000 characters.';
  return errors;
}

// skipAiCheck: "Generate anyway" after the AI asked for a clearer brief. The
// rule checks still apply; the flag is sent only when set.
export function briefPayload(form, { skipAiCheck = false } = {}) {
  return {
    topic: form.topic.trim(),
    audience: form.audience,
    audience_other: form.audience === 'other' ? form.audience_other.trim() : null,
    duration_min: Number(form.duration_min),
    goal: form.goal,
    tone: form.tone,
    theme: form.theme,
    notes: form.notes.trim(),
    use_profile: true,
    ...(skipAiCheck ? { skip_ai_check: true } : {}),
  };
}
