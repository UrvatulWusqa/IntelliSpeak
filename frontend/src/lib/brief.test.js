import { beforeAll, describe, expect, it } from 'vitest';
import { DURATION_OPTIONS, INITIAL_BRIEF, briefPayload, validateBrief } from './brief';
import { loadBriefWords } from './briefRules';

beforeAll(() => loadBriefWords());

const brief = (over = {}) => ({ ...INITIAL_BRIEF, topic: 'Social media and sleep', ...over });

describe('validateBrief', () => {
  it('accepts the defaults with a topic', () => {
    expect(validateBrief(brief())).toEqual({});
  });

  it('checks the topic length after trimming', () => {
    expect(validateBrief(brief({ topic: '  abcd  ' })).topic).toMatch(/at least 5/);
    // Real words: a run of one letter is now a repeat (FR2.2.1).
    const long = (n) => 'Sleep and study '.repeat(13).slice(0, n);
    expect(validateBrief(brief({ topic: long(201) })).topic).toMatch(/200/);
    expect(validateBrief(brief({ topic: long(200) })).topic).toBeUndefined();
  });

  it('applies the topic and audience rules with their messages (FR2.2.1)', () => {
    expect(validateBrief(brief({ topic: 'asdfgh jkl' })).topic).toMatch(/doesn’t look like a topic/);
    expect(validateBrief(brief({ topic: 'aaaaaa' })).topic).toMatch(/repeated letters/);
    expect(validateBrief(brief({ topic: '12345 67890' })).topic).toMatch(/at least 2 words/);
    expect(validateBrief(brief({ topic: 'Pakistan mein taleem ka nizam' }))).toEqual({});
    expect(validateBrief(brief({ audience: 'other', audience_other: 'HR' })).audience_other).toMatch(/3 to 100/);
    expect(validateBrief(brief({ audience: 'other', audience_other: 'asdf' })).audience_other).toMatch(/real words/);
  });

  it('needs a description only when the audience is Other', () => {
    expect(validateBrief(brief({ audience: 'other', audience_other: ' a ' })).audience_other).toBeDefined();
    expect(validateBrief(brief({ audience: 'other', audience_other: 'Grade 9 students' }))).toEqual({});
    expect(validateBrief(brief({ audience: 'panel', audience_other: '' }))).toEqual({});
  });

  it('allows only the lengths in the menu: 2, 5, 8 or 10 minutes', () => {
    expect(DURATION_OPTIONS.map((o) => o.label)).toEqual(['2 mins', '5 mins', '8 mins', '10 mins']);
    for (const bad of ['', '1', '3', '30', '2.5', 'eight']) {
      expect(validateBrief(brief({ duration_min: bad })).duration_min).toBeDefined();
    }
    for (const ok of ['2', '5', '8', '10']) expect(validateBrief(brief({ duration_min: ok }))).toEqual({});
  });

  it('limits notes to 1,000 characters', () => {
    expect(validateBrief(brief({ notes: 'x'.repeat(1001) })).notes).toBeDefined();
    expect(validateBrief(brief({ notes: 'x'.repeat(1000) }))).toEqual({});
  });
});

describe('briefPayload', () => {
  it('trims text, converts minutes and drops the custom audience unless chosen', () => {
    expect(briefPayload(brief({ topic: '  Sleep  ', duration_min: '10', notes: ' a ', audience_other: 'x' }))).toEqual({
      topic: 'Sleep', audience: 'classmates', audience_other: null, duration_min: 10, goal: 'inform',
      tone: 'conversational', theme: 'indigo', notes: 'a', use_profile: true,
    });
    expect(briefPayload(brief({ audience: 'other', audience_other: ' Nurses ' })).audience_other).toBe('Nurses');
  });

  it('adds skip_ai_check only for Generate anyway', () => {
    expect(briefPayload(brief())).not.toHaveProperty('skip_ai_check');
    expect(briefPayload(brief(), { skipAiCheck: true }).skip_ai_check).toBe(true);
  });
});
