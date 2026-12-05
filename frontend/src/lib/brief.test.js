import { describe, expect, it } from 'vitest';
import { INITIAL_BRIEF, briefPayload, validateBrief } from './brief';

const brief = (over = {}) => ({ ...INITIAL_BRIEF, topic: 'Social media and sleep', ...over });

describe('validateBrief', () => {
  it('accepts the defaults with a topic', () => {
    expect(validateBrief(brief())).toEqual({});
  });

  it('checks the topic length after trimming', () => {
    expect(validateBrief(brief({ topic: '  abcd  ' })).topic).toMatch(/at least 5/);
    expect(validateBrief(brief({ topic: 'x'.repeat(201) })).topic).toMatch(/200/);
    expect(validateBrief(brief({ topic: 'x'.repeat(200) })).topic).toBeUndefined();
  });

  it('needs a description only when the audience is Other', () => {
    expect(validateBrief(brief({ audience: 'other', audience_other: ' a ' })).audience_other).toBeDefined();
    expect(validateBrief(brief({ audience: 'other', audience_other: 'Grade 9 students' }))).toEqual({});
    expect(validateBrief(brief({ audience: 'panel', audience_other: '' }))).toEqual({});
  });

  it('allows whole minutes from 2 to 30', () => {
    for (const bad of ['', '1', '31', '2.5', 'eight']) {
      expect(validateBrief(brief({ duration_min: bad })).duration_min).toBeDefined();
    }
    for (const ok of ['2', '30']) expect(validateBrief(brief({ duration_min: ok }))).toEqual({});
  });

  it('limits notes to 1,000 characters', () => {
    expect(validateBrief(brief({ notes: 'x'.repeat(1001) })).notes).toBeDefined();
    expect(validateBrief(brief({ notes: 'x'.repeat(1000) }))).toEqual({});
  });
});

describe('briefPayload', () => {
  it('trims text, converts minutes and drops the custom audience unless chosen', () => {
    expect(briefPayload(brief({ topic: '  Sleep  ', duration_min: '12', notes: ' a ', audience_other: 'x' }))).toEqual({
      topic: 'Sleep', audience: 'classmates', audience_other: null, duration_min: 12, goal: 'inform',
      tone: 'conversational', theme: 'indigo', notes: 'a', use_profile: true,
    });
    expect(briefPayload(brief({ audience: 'other', audience_other: ' Nurses ' })).audience_other).toBe('Nurses');
  });
});
