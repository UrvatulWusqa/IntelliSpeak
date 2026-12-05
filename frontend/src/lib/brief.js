// The brief form (M2-2): options and checks that mirror OutlineRequest in
// backend/app/schemas/content.py and spec 5.2.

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
export const INITIAL_BRIEF = {
  topic: '', audience: 'classmates', audience_other: '', duration_min: '8', goal: 'inform',
  tone: 'conversational', theme: 'indigo', notes: '',
};

// Same limits as the server (spec 5.2), checked before sending.
export function validateBrief(form) {
  const errors = {};
  const topic = form.topic.trim();
  if (topic.length < 5) errors.topic = 'Enter a topic of at least 5 characters.';
  else if (topic.length > 200) errors.topic = 'Keep the topic under 200 characters.';
  if (form.audience === 'other') {
    const other = form.audience_other.trim();
    if (other.length < 2) errors.audience_other = 'Describe your audience in a few words.';
    else if (other.length > 100) errors.audience_other = 'Keep this under 100 characters.';
  }
  const minutes = Number(form.duration_min);
  if (!Number.isInteger(minutes) || minutes < 2 || minutes > 30) errors.duration_min = 'Choose a whole number from 2 to 30.';
  if (!form.goal) errors.goal = 'Choose a goal.';
  if (form.notes.trim().length > 1000) errors.notes = 'Keep this under 1,000 characters.';
  return errors;
}

export function briefPayload(form) {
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
  };
}
