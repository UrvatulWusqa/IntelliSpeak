import { describe, expect, it } from 'vitest';
import { errorMessage, fieldErrors, jobErrorMessage } from './errorMessages';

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
