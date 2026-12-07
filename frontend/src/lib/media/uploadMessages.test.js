import { describe, expect, it } from 'vitest';
import { overallProgress, uploadErrorMessage } from './uploadMessages';

describe('upload messages', () => {
  it('uses recording wording for codes Module 2 also uses', () => {
    expect(uploadErrorMessage('file_type_invalid')).toMatch(/MP4, MOV or WebM/);
    expect(uploadErrorMessage('not_found')).toMatch(/recording/);
    expect(uploadErrorMessage('too_long')).toMatch(/10 minutes/);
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
