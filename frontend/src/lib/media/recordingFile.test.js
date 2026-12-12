import { describe, expect, it } from 'vitest';
import {
  AUDIO_BITRATE, MAX_COMPRESSED_BYTES, MAX_ORIGINAL_BYTES, VIDEO_BITRATE, fileProblem, formatDuration, formatSize,
  probeProblem, targetSize, titleFromName, titleProblem, videoBitrateFor, videoMime,
} from './recordingFile';

const ok = { duration: 120, hasAudio: true, hasVideo: true, canCompress: true };

describe('recording file checks', () => {
  it('takes MP4, MOV and WebM by type or extension', () => {
    expect(videoMime({ name: 'talk.mp4', type: 'video/mp4' })).toBe('video/mp4');
    expect(videoMime({ name: 'talk.MOV', type: '' })).toBe('video/quicktime');
    expect(videoMime({ name: 'talk.webm', type: '' })).toBe('video/webm');
    expect(videoMime({ name: 'clip.m4v', type: '' })).toBe('video/mp4');
    expect(videoMime({ name: 'talk.avi', type: 'video/x-msvideo' })).toBeNull();
    expect(fileProblem({ name: 'slides.pptx', type: '' })).toBe('file_type_invalid');
    expect(fileProblem(null)).toBe('file_type_invalid');
    expect(fileProblem({ name: 'a.mov', type: 'video/quicktime' })).toBeNull();
  });

  it('rejects long, short, silent, unreadable and (without compression) large videos', () => {
    expect(probeProblem(ok, 10)).toBeNull();
    expect(probeProblem({ ...ok, duration: 600 }, 10)).toBeNull();
    expect(probeProblem({ ...ok, duration: 600.5 }, 10)).toBe('too_long');
    expect(probeProblem({ ...ok, duration: 119.6 }, 10)).toBeNull(); // shown as 2:00
    expect(probeProblem({ ...ok, duration: 119.4 }, 10)).toBe('too_short');
    expect(probeProblem({ ...ok, duration: 30, hasAudio: false }, 10)).toBe('too_short');
    expect(probeProblem({ ...ok, hasAudio: false }, 10)).toBe('no_audio');
    expect(probeProblem({ ...ok, duration: 0 }, 10)).toBe('unreadable');
    expect(probeProblem(null, 10)).toBe('unreadable');
    expect(probeProblem({ ...ok, canCompress: false }, MAX_ORIGINAL_BYTES)).toBeNull();
    expect(probeProblem({ ...ok, canCompress: false }, MAX_ORIGINAL_BYTES + 1)).toBe('needs_compression');
    expect(probeProblem(ok, MAX_ORIGINAL_BYTES * 5)).toBeNull();
  });

  it('prefills and checks the title', () => {
    expect(titleFromName('my_class_talk.final.mp4')).toBe('my class talk.final');
    expect(titleFromName('.mp4')).toBe('Untitled recording');
    expect(titleFromName(`${'a'.repeat(200)}.mov`)).toHaveLength(120);
    expect(titleProblem('  ')).toMatch(/title/);
    expect(titleProblem('a'.repeat(121))).toMatch(/120/);
    expect(titleProblem(' Talk ')).toBeNull();
  });

  it('scales to 720p without upscaling, keeping even sizes', () => {
    expect(targetSize(1920, 1080)).toEqual({ width: 1280, height: 720 });
    expect(targetSize(1080, 1920)).toEqual({ width: 720, height: 1280 });
    expect(targetSize(640, 360)).toEqual({ width: 640, height: 360 });
    expect(targetSize(1281, 721)).toEqual({ width: 1280, height: 720 });
    expect(targetSize(3840, 1634).height % 2).toBe(0);
    expect(targetSize(0, 0)).toEqual({ width: 0, height: 0 });
  });

  it('formats length and size', () => {
    expect(formatDuration(0)).toBe('0:00');
    expect(formatDuration(65.4)).toBe('1:05');
    expect(formatDuration(600)).toBe('10:00');
    expect(formatSize(500)).toBe('1 KB');
    expect(formatSize(5 * 1024 * 1024)).toBe('5.0 MB');
    expect(formatSize(57 * 1024 * 1024)).toBe('57 MB');
  });

  it('keeps 1.2 Mbps for most videos and lowers it so 10 minutes fit at constant bitrate', () => {
    expect(videoBitrateFor(30)).toBe(VIDEO_BITRATE);
    expect(videoBitrateFor(500)).toBe(VIDEO_BITRATE);
    expect(videoBitrateFor(0)).toBe(VIDEO_BITRATE);
    const tenMinutes = videoBitrateFor(600);
    expect(tenMinutes).toBeLessThanOrEqual(VIDEO_BITRATE);
    expect(((tenMinutes + AUDIO_BITRATE) * 600) / 8).toBeLessThanOrEqual(100 * 1024 * 1024);
    expect(((tenMinutes + AUDIO_BITRATE) * 600) / 8).toBeLessThan(MAX_COMPRESSED_BYTES);
  });
});
