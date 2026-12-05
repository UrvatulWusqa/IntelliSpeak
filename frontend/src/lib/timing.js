// Speaking-time maths (spec 6.1). The same functions as
// backend/app/services/content/timing.py, tested against shared/timing-cases.json.
// All rounding is integer arithmetic with halves rounded up, so both sides agree.

export const DEFAULT_WPM = 140;
export const MIN_SLIDES = 3;
export const MAX_SLIDES = 25;

// Weights in tenths: the first and last slides get 0.7 of a normal slide's words.
const END_WEIGHT = 7;
const MIDDLE_WEIGHT = 10;

// Words in a script: split on whitespace after trimming.
export function wordCount(text) {
  const trimmed = (text ?? '').trim();
  return trimmed ? trimmed.split(/\s+/).length : 0;
}

export function targetWords(durationMin, wpm = DEFAULT_WPM) {
  return durationMin * wpm;
}

// min(25, max(3, round(1.1 x minutes))), computed exactly as round((11m + 5) / 10).
export function slideCount(durationMin) {
  return Math.min(MAX_SLIDES, Math.max(MIN_SLIDES, Math.floor((11 * durationMin + 5) / 10)));
}

// A talk length for an imported deck: about 1.1 slides a minute, 2 to 30
// minutes (round(slides / 1.1), halves up, as in timing.py).
export function suggestedMinutes(slides) {
  return Math.min(30, Math.max(2, Math.floor((20 * slides + 11) / 22)));
}

function weights(n) {
  if (n <= 0) return [];
  if (n === 1) return [MIDDLE_WEIGHT];
  return [END_WEIGHT, ...Array(n - 2).fill(MIDDLE_WEIGHT), END_WEIGHT];
}

// Splits `target` words over `n` slides by weight; the budgets add up to exactly
// `target`. Leftover words go to the largest remainders, middle slides first on ties.
export function slideBudgets(target, n) {
  const w = weights(n);
  if (!w.length) return [];
  const total = w.reduce((a, b) => a + b, 0);
  const shares = w.map((x) => [Math.floor((target * x) / total), (target * x) % total]);
  const budgets = shares.map(([whole]) => whole);
  const leftover = target - budgets.reduce((a, b) => a + b, 0);
  const isEnd = (i) => n > 1 && (i === 0 || i === n - 1);
  const order = [...Array(n).keys()].sort(
    (a, b) => shares[b][1] - shares[a][1] || Number(isEnd(a)) - Number(isEnd(b)) || a - b,
  );
  order.slice(0, leftover).forEach((i) => {
    budgets[i] += 1;
  });
  return budgets;
}

// round(words / wpm x 60), halves up.
export function estSeconds(words, wpm = DEFAULT_WPM) {
  return Math.floor((words * 120 + wpm) / (2 * wpm));
}

// "about N min", to the nearest whole minute and at least 1.
export function formatDeckTime(seconds) {
  return `about ${Math.max(1, Math.floor((seconds * 2 + 60) / 120))} min`;
}

// "about M:SS".
export function formatSlideTime(seconds) {
  const s = Math.max(0, seconds);
  return `about ${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}
