import { describe, expect, it } from 'vitest';
import { matchesSearch, presentationMeta, presentationPage, presentationPath, statusInfo } from './presentationStatus';
import { errorMessage, fieldErrors } from './errorMessages';

describe('presentation status (spec 6.11)', () => {
  it.each([
    ['outline', 'Outline only', '/presentations/p1/outline'],
    ['generating', 'Writing script…', '/presentations/p1/outline'],
    ['failed', 'Script failed', '/presentations/p1/outline'],
    ['needs_script', 'Needs a script', '/presentations/p1'],
    ['ready', 'Ready to practise', '/presentations/p1'],
  ])('%s shows "%s" and opens %s', (status, label, path) => {
    expect(statusInfo(status).label).toBe(label);
    expect(presentationPath({ id: 'p1', status })).toBe(path);
  });

  it.each(['generating', 'failed', 'needs_script', 'ready'])('an imported deck in %s opens the editor', (status) => {
    expect(presentationPage({ status, source: 'import' })).toBe('editor');
    expect(presentationPath({ id: 'p1', status, source: 'import' })).toBe('/presentations/p1');
  });

  it('describes a row like the M2-1 mockup', () => {
    expect(presentationMeta({ slide_count: 8, est_seconds: 0, duration_min: 6, source: 'ai' })).toBe('8 slides · 6 min · AI generated');
    expect(presentationMeta({ slide_count: 10, est_seconds: 470, duration_min: 8, source: 'ai' })).toBe('10 slides · 8 min · AI generated');
    expect(presentationMeta({ slide_count: 14, est_seconds: 0, duration_min: null, source: 'import' })).toBe('14 slides · Imported');
    expect(presentationMeta({ slide_count: 1, est_seconds: 20, duration_min: null, source: 'import' })).toBe('1 slide · 1 min · Imported');
  });

  it('searches titles ignoring case and spaces', () => {
    const deck = { title: 'Climate Change and Urban Planning' };
    expect(matchesSearch(deck, '  urban ')).toBe(true);
    expect(matchesSearch(deck, '')).toBe(true);
    expect(matchesSearch(deck, 'machine')).toBe(false);
  });
});

describe('error messages (spec 5.3)', () => {
  // Same shape as ApiError (lib/api.js), without loading the Supabase client.
  const err = (code, data = {}) => ({ message: 'server text', code, data });

  it('uses the mapped wording, not the server text', () => {
    expect(errorMessage(err('ai_unavailable'))).toBe('The AI didn’t respond. Try again in a minute.');
    expect(errorMessage(err('something_new'))).toBe('Something went wrong. Try again.');
  });

  it('puts the reset time into quota messages', () => {
    const resetsAt = '2026-12-05T08:00:00Z';
    const time = new Date(resetsAt).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
    expect(errorMessage(err('ai_quota_exceeded', { bucket: 'generation', resets_at: resetsAt })))
      .toBe(`You’ve used today’s AI generations. They reset at ${time}.`);
    expect(errorMessage(err('ai_quota_exceeded', { bucket: 'refine', resets_at: resetsAt })))
      .toBe(`You’ve used today’s refine messages. They reset at ${time}.`);
    expect(errorMessage(err('ai_busy', { resets_at: resetsAt }))).toBe(`AI is busy today. Try again after ${time}.`);
  });

  it('collects field messages from a validation error', () => {
    const error = err('validation_error', { errors: [{ field: 'topic', message: 'Too short' }] });
    expect(fieldErrors(error)).toEqual({ topic: 'Too short' });
    expect(fieldErrors(err('ai_busy'))).toEqual({});
  });
});
