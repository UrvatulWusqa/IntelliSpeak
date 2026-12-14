import { describe, expect, it } from 'vitest';
import { errorMessage, fieldErrors, jobErrorMessage, verdictMessage } from './errorMessages';

describe('errorMessage', () => {
  it('uses the wording for the code', () => {
    expect(errorMessage({ code: 'job_in_progress' })).toBe('The script is already being written.');
  });

  it('fills in the reset time and picks the bucket for quota errors', () => {
    const resets = '2026-12-05T08:00:00Z';
    const time = new Date(resets).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    expect(errorMessage({ code: 'ai_quota_exceeded', data: { bucket: 'generation', resets_at: resets } }))
      .toBe(`You’ve used today’s AI generations. They reset at ${time}.`);
    expect(errorMessage({ code: 'ai_quota_exceeded', data: { bucket: 'refine', resets_at: resets } }))
      .toContain('refine messages');
  });

  it('falls back for unknown codes', () => {
    expect(errorMessage({ code: 'something_new' })).toBe('Something went wrong. Try again.');
    expect(errorMessage(undefined)).toBe('Something went wrong. Try again.');
  });
});

describe('import errors', () => {
  it('says how many slides a deck has', () => {
    expect(errorMessage({ code: 'too_many_slides', data: { slide_count: 61 } })).toBe('This deck has 61 slides; the limit is 60.');
    expect(errorMessage({ code: 'too_many_slides', data: {} })).toBe('This deck has too many slides; the limit is 60.');
  });

  it('has wording for every rejection', () => {
    for (const code of ['file_too_large', 'file_type_invalid', 'legacy_ppt', 'file_encrypted', 'file_corrupt',
      'no_text_found', 'conversion_failed', 'upload_failed']) {
      expect(errorMessage({ code, data: {} })).not.toBe('Something went wrong. Try again.');
    }
  });
});

describe('fieldErrors', () => {
  it('keys validation messages by field, and is empty for other errors', () => {
    const error = { code: 'validation_error', data: { errors: [{ field: 'topic', message: 'Too short' }] } };
    expect(fieldErrors(error)).toEqual({ topic: 'Too short' });
    expect(fieldErrors({ code: 'ai_busy' })).toEqual({});
  });
});

describe('brief checks (FR2.2.1, FR2.8.5)', () => {
  it('maps the server’s rule codes to field messages', () => {
    const error = { code: 'topic_gibberish', data: { errors: [
      { field: 'topic', code: 'topic_gibberish', message: 'server text' },
      { field: 'audience_other', code: 'audience_other_length', message: 'server text' }] } };
    expect(fieldErrors(error)).toEqual({
      topic: 'This doesn’t look like a topic yet. Describe what your talk is about in a few words.',
      audience_other: 'Describe your audience in 3 to 100 characters.',
    });
  });

  it('shows the AI’s verdict, and the daily limit', () => {
    expect(verdictMessage({ status: 'needs_clarification', reason: 'Too vague.' })).toBe('Too vague.');
    expect(verdictMessage({ status: 'invalid', reason: '' }))
      .toBe('We couldn’t understand this topic. Please describe what your presentation is about.');
    expect(verdictMessage({ status: 'rejected' })).toBe('We can’t make an outline for this topic.');
    expect(errorMessage({ code: 'invalid_brief_limit', data: { limit: 5 } }))
      .toBe('You’ve sent 5 briefs that couldn’t be used today, so new outlines are paused until tomorrow.');
  });
});

describe('jobErrorMessage', () => {
  it('prefers the message the server saved', () => {
    expect(jobErrorMessage({ job_label: 'Saved message', job_error: 'ai_unavailable' })).toBe('Saved message');
  });

  it('falls back to the code, then to the generic text', () => {
    expect(jobErrorMessage({ job_error: 'interrupted' })).toBe('Writing the script was interrupted. Try again.');
    expect(jobErrorMessage({ job_error: 'ai_quota_exceeded' })).toBe('Something went wrong. Try again.');
    expect(jobErrorMessage({})).toBe('Something went wrong. Try again.');
  });
});
