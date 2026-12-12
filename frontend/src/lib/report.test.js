import { describe, expect, it } from 'vitest';
import {
  DEFAULT_TAB,
  RECORDING_DELETED,
  canRetry,
  exerciseCount,
  formatClock,
  formatDuration,
  hasStoredAudio,
  mediaGone,
  metricCards,
  paceBars,
  parseTab,
  qualityNotes,
  reasonMessage,
  refreshDelay,
  reportStatus,
  seekTime,
  sessionMeta,
} from './report';

const METRICS = {
  avg_wpm: { value: 132, unit: 'wpm', label: 'measured' },
  pace_consistency: { value: 76, unit: '%', label: 'measured' },
  fillers_total: { value: 7, definite: 5, contextual: 2, per_min: 0.86, label: 'measured' },
  longest_pause: { value: 2.44, unit: 's', label: 'measured' },
  pitch_variation: { value: 31.5, unit: 'Hz', label: 'measured' },
  pitch_range: { value: 5.23, unit: 'semitones', label: 'measured' },
  hesitations: { value: 3, label: 'estimated' },
};

describe('tabs', () => {
  it('opens Speech & Voice unless the URL names a known tab', () => {
    expect(parseTab('')).toBe(DEFAULT_TAB);
    expect(DEFAULT_TAB).toBe('speech');
    expect(parseTab('?tab=overview')).toBe('overview');
    expect(parseTab('?tab=content')).toBe('content');
    expect(parseTab('?tab=nonsense')).toBe('speech');
  });
});

describe('formatting', () => {
  it('formats times as mm:ss, with hours when needed', () => {
    expect(formatClock(48)).toBe('00:48');
    expect(formatClock(192.9)).toBe('03:12');
    expect(formatClock(3725)).toBe('1:02:05');
    expect(formatClock(-3)).toBe('00:00');
    expect(formatClock(null)).toBe('00:00');
  });

  it('formats durations in words', () => {
    expect(formatDuration(494.2)).toBe('8 min 14 sec');
    expect(formatDuration(60)).toBe('1 min');
    expect(formatDuration(42)).toBe('42 sec');
    expect(formatDuration(null)).toBeNull();
  });

  it('builds the header line from type, date and duration', () => {
    const line = sessionMeta({ session_type: 'upload', created_at: '2025-10-24T10:00:00Z', duration_seconds: 494.2 }, 'en-US');
    expect(line).toBe('Uploaded recording · October 24, 2025 · 8 min 14 sec');
    expect(sessionMeta({ session_type: 'upload', created_at: null, duration_seconds: null })).toBe('Uploaded recording');
  });

  it('names each status as the report shows it', () => {
    expect(reportStatus('report_ready').label).toBe('Complete');
    expect(reportStatus('partial_results').label).toBe('Partial results');
    expect(reportStatus('failed').label).toBe('Failed');
    expect(reportStatus('processing').label).toBe('Processing');
  });

  it('counts exercises', () => {
    expect(exerciseCount(2)).toBe('Practise: 2 exercises');
    expect(exerciseCount(1)).toBe('Practise: 1 exercise');
  });
});

describe('metricCards', () => {
  it('shows the five M9 cards with pace consistency in place of rhythm', () => {
    const cards = metricCards(METRICS);
    expect(cards.map((c) => c.label)).toEqual(['Average pace', 'Filler words', 'Longest pause', 'Pitch variation', 'Pace consistency']);
    const [pace, fillers, pause, pitch, consistency] = cards;
    expect(pace).toMatchObject({ value: '132 wpm', chip: 'Measured' });
    expect(fillers).toMatchObject({ value: '7 total', detail: '5 certain, 2 likely' });
    expect(fillers.note).toEqual({ text: 'Possible hesitations: 3', chip: 'Estimated' });
    expect(pause.value).toBe('2.4 sec');
    expect(pitch).toMatchObject({ value: '32 Hz', detail: '5.2 semitone range' });
    expect(consistency).toMatchObject({ value: '76%', detail: 'How evenly your pace held' });
  });

  it('leaves out the split and hesitations when there are none', () => {
    const fillers = metricCards({ ...METRICS, fillers_total: { value: 0, definite: 0, contextual: 0 }, hesitations: { value: 0 } })[1];
    expect(fillers.value).toBe('0 total');
    expect(fillers.detail).toBeNull();
    expect(fillers.note).toBeNull();
  });

  it('shows no value for what could not be measured', () => {
    const cards = metricCards({ ...METRICS, pitch_variation: { value: null, label: 'measured' }, pitch_range: { value: null },
      pace_consistency: { value: null } });
    expect(cards[3]).toMatchObject({ value: null, detail: null });
    expect(cards[4].value).toBeNull();
    expect(metricCards(undefined).every((c) => c.value === null)).toBe(true);
  });
});

describe('reasons and retry', () => {
  const now = Date.parse('2026-12-09T12:00:00Z');
  const failed = { status: 'failed', media_status: 'ready', retention_expires_at: '2026-12-20T00:00:00Z' };

  it('explains each failure, with a fallback', () => {
    expect(reasonMessage('no_speech')).toMatch(/enough speech/);
    expect(reasonMessage('audio_too_quiet')).toMatch(/too quiet/);
    expect(reasonMessage('timeout')).toMatch(/too long/);
    expect(reasonMessage('something_new')).toBe(reasonMessage('internal_error'));
  });

  it('offers Retry only while the audio is stored and a retry could help', () => {
    expect(canRetry(failed, 'internal_error', now)).toBe(true);
    expect(canRetry({ ...failed, status: 'partial_results' }, 'timeout', now)).toBe(true);
    expect(canRetry({ ...failed, media_status: 'audio_ready' }, null, now)).toBe(true);
    expect(canRetry(failed, 'no_speech', now)).toBe(false);
    expect(canRetry(failed, 'audio_too_quiet', now)).toBe(false);
    expect(canRetry({ ...failed, status: 'report_ready' }, 'internal_error', now)).toBe(false);
    expect(canRetry({ ...failed, media_status: 'deleted' }, 'internal_error', now)).toBe(false);
    expect(canRetry({ ...failed, retention_expires_at: '2026-12-01T00:00:00Z' }, 'internal_error', now)).toBe(false);
    expect(canRetry(null, 'internal_error', now)).toBe(false);
  });

  it('treats the recording as gone once deleted or past retention', () => {
    expect(mediaGone({ media_status: 'deleted' }, now)).toBe(true);
    expect(mediaGone({ media_status: 'ready', retention_expires_at: '2026-12-09T11:59:59Z' }, now)).toBe(true);
    expect(mediaGone({ media_status: 'ready', retention_expires_at: null }, now)).toBe(false);
    expect(hasStoredAudio({ media_status: 'pending' }, now)).toBe(false);
    expect(RECORDING_DELETED).toMatch(/14 days/);
  });
});

describe('quality notes', () => {
  it('describes each warning and adds a note when confidence is low', () => {
    expect(qualityNotes({ confidence: 'high', warnings: [] })).toEqual([]);
    expect(qualityNotes({ confidence: 'medium', warnings: ['noisy'] })).toHaveLength(1);
    const notes = qualityNotes({ confidence: 'low', warnings: ['clipped', 'short', 'unknown'] });
    expect(notes).toHaveLength(3);
    expect(notes[2]).toMatch(/rough guide/);
    expect(qualityNotes(null)).toEqual([]);
  });
});

describe('playback timing', () => {
  it('starts 2 seconds early, never before the start', () => {
    expect(seekTime(48)).toBe(46);
    expect(seekTime(1)).toBe(0);
  });

  it('refreshes the link 2 minutes before it expires, at least 5 seconds from now', () => {
    const now = Date.parse('2026-12-09T12:00:00Z');
    expect(refreshDelay('2026-12-09T13:00:00Z', now)).toBe(3_600_000 - 120_000);
    expect(refreshDelay('2026-12-09T12:01:00Z', now)).toBe(5_000);
    expect(refreshDelay('not a date', now)).toBeNull();
  });
});

describe('paceBars', () => {
  it('scales bars to the fastest and labels the axis', () => {
    const { bars, ticks } = paceBars([
      { s: 0, e: 40, wpm: 120 }, { s: 40, e: 80, wpm: 160 }, { s: 80, e: 120, wpm: 80 },
    ], 1);
    expect(bars.map((b) => b.height)).toEqual([0.75, 1, 0.5]);
    expect(bars[1].fastest).toBe(true);
    expect(bars[1].label).toBe('00:40 to 01:20: 160 wpm (fastest)');
    expect(bars[1].range).toBe('00:40 to 01:20');
    expect(ticks).toEqual(['00:00', '01:00', '02:00']);
  });

  it('copes with no segments and no fastest', () => {
    expect(paceBars([])).toEqual({ bars: [], ticks: [] });
    expect(paceBars([{ s: 0, e: 20, wpm: 0 }], null).bars[0]).toMatchObject({ height: 0, fastest: false });
  });
});
