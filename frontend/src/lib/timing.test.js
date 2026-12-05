import { describe, expect, it } from 'vitest';
import cases from '../../../shared/timing-cases.json';
import {
  estSeconds,
  formatDeckTime,
  formatSlideTime,
  slideBudgets,
  slideCount,
  suggestedMinutes,
  targetWords,
  wordCount,
} from './timing';

// The same cases run in backend/tests/test_timing.py.
describe('timing (shared cases)', () => {
  it.each(cases.word_count)('wordCount($text) = $words', ({ text, words }) => {
    expect(wordCount(text)).toBe(words);
  });

  it.each(cases.target_words)('targetWords($minutes)', ({ minutes, words }) => {
    expect(targetWords(minutes, cases.wpm)).toBe(words);
  });

  it.each(cases.slide_count)('slideCount($minutes) = $slides', ({ minutes, slides }) => {
    expect(slideCount(minutes)).toBe(slides);
  });

  it.each(cases.suggested_minutes)('suggestedMinutes($slides) = $minutes', ({ slides, minutes }) => {
    expect(suggestedMinutes(slides)).toBe(minutes);
  });

  it.each(cases.slide_budgets)('slideBudgets($target, $slides)', ({ target, slides, budgets }) => {
    const out = slideBudgets(target, slides);
    expect(out).toEqual(budgets);
    expect(out.reduce((a, b) => a + b, 0)).toBe(target);
  });

  it.each(cases.est_seconds)('estSeconds($words) = $seconds', ({ words, seconds }) => {
    expect(estSeconds(words, cases.wpm)).toBe(seconds);
  });

  it.each(cases.deck_time)('formatDeckTime($seconds)', ({ seconds, text }) => {
    expect(formatDeckTime(seconds)).toBe(text);
  });

  it.each(cases.slide_time)('formatSlideTime($seconds)', ({ seconds, text }) => {
    expect(formatSlideTime(seconds)).toBe(text);
  });
});

describe('timing (rules)', () => {
  it('budgets add up to the target for every length from 2 to 30 minutes', () => {
    for (let m = 2; m <= 30; m += 1) {
      const budgets = slideBudgets(targetWords(m), slideCount(m));
      expect(budgets).toHaveLength(slideCount(m));
      expect(budgets.reduce((a, b) => a + b, 0)).toBe(targetWords(m));
    }
  });
});
