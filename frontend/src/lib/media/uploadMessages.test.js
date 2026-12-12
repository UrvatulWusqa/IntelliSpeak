import { describe, expect, it } from 'vitest';
import { allowanceNotice, formatResetDate, overallProgress, uploadErrorMessage } from './uploadMessages';

describe('upload messages', () => {
  it('uses recording wording for codes Module 2 also uses', () => {
    expect(uploadErrorMessage('file_type_invalid')).toMatch(/MP4, MOV or WebM/);
    expect(uploadErrorMessage('not_found')).toMatch(/recording/);
    expect(uploadErrorMessage('too_long')).toMatch(/10 minutes/);
    expect(uploadErrorMessage('too_short')).toMatch(/at least 2 minutes/);
  });

  it('falls back to the shared messages', () => {
    expect(uploadErrorMessage('network_error')).toBeTruthy();
  });
});

describe('overall progress', () => {
  it('runs from 0 to 1 across the stages', () => {
    expect(overallProgress('preparing_audio', 0, true)).toBe(0);
    expect(overallProgress('uploading_audio', 0, true)).toBeCloseTo(0.15);
    expect(overallProgress('compressing_video', 0.5, true)).toBeCloseTo(0.525);
    expect(overallProgress('uploading_video', 1, true)).toBeCloseTo(1);
    expect(overallProgress('uploading_video', 0, false)).toBeCloseTo(0.4);
    expect(overallProgress('done', null, false)).toBe(1);
    expect(overallProgress('idle', null, false)).toBe(0);
  });
});

describe('the monthly analysis allowance', () => {
  const resets = '2027-01-01T00:00:00Z';

  it('names the reset day in the busy message, in UTC', () => {
    expect(formatResetDate(resets)).toBe('1 January');
    expect(uploadErrorMessage('analysis_busy', { resets_at: resets }))
      .toBe('Analysis is paused until 1 January, when the monthly allowance resets.');
    expect(uploadErrorMessage('analysis_busy')).toBe('Analysis is paused until the monthly allowance resets.');
  });

  it('says nothing with plenty left, no cap, or no count', () => {
    expect(allowanceNotice({ runner: 'modal', used: 50, limit: 120, resets_at: resets })).toBeNull();
    expect(allowanceNotice({ runner: 'local', used: 500, limit: null, resets_at: null })).toBeNull();
    expect(allowanceNotice(null)).toBeNull();
  });

  it('warns when ten or fewer are left', () => {
    expect(allowanceNotice({ used: 110, limit: 120, resets_at: resets }))
      .toEqual({ kind: 'low', message: '10 analyses left until 1 January.' });
    expect(allowanceNotice({ used: 119, limit: 120, resets_at: resets }).message).toBe('1 analysis left until 1 January.');
  });

  it('blocks once none are left', () => {
    expect(allowanceNotice({ used: 125, limit: 120, resets_at: resets })).toEqual({
      kind: 'blocked', message: 'Analysis is paused until 1 January, when the monthly allowance resets.' });
  });
});
