import { describe, expect, it } from 'vitest';
import {
  coachingInsight,
  formatChange,
  formatPracticeTime,
  relativeTime,
  reportReadyNotice,
  skillBreakdown,
  summarize,
} from './dashboard';

const NOW = new Date('2026-12-02T12:00:00Z').getTime();
const daysAgo = (d) => new Date(NOW - d * 86_400_000).toISOString();

let n = 0;
const session = (over) => ({
  id: `s${++n}`,
  title: `Session ${n}`,
  session_type: 'recording',
  status: 'report_ready',
  overall_score: 70,
  duration_seconds: 600,
  created_at: daysAgo(1),
  report_completed_at: null,
  ...over,
});

describe('summarize', () => {
  it('counts only completed sessions and averages only valid reports', () => {
    const sessions = [
      session({ overall_score: 80 }),
      session({ status: 'partial_results', overall_score: 10 }),
      session({ status: 'processing', overall_score: null }),
      session({ status: 'failed', overall_score: null }),
    ];
    const { current } = summarize(sessions, '30', NOW);
    expect(current.total).toBe(2);
    expect(current.avgScore).toBe(80);
    expect(current.practiceSeconds).toBe(1200);
  });

  it('compares with the previous period of the same length', () => {
    const sessions = [
      session({ overall_score: 80, created_at: daysAgo(2) }),
      session({ overall_score: 90, created_at: daysAgo(3) }),
      session({ overall_score: 70, created_at: daysAgo(10) }), // previous 7-day window
      session({ overall_score: 10, created_at: daysAgo(20) }), // outside both
    ];
    const { current, change } = summarize(sessions, '7', NOW);
    expect(current).toEqual({ total: 2, avgScore: 85, practiceSeconds: 1200 });
    expect(change).toEqual({ total: 1, avgScore: 15, practiceSeconds: 600 });
  });

  it('has no score change when either period has no valid report', () => {
    const { change } = summarize([session({ created_at: daysAgo(1) })], '7', NOW);
    expect(change.avgScore).toBeNull();
  });

  it('has no comparison for all time', () => {
    expect(summarize([session()], 'all', NOW).change).toBeNull();
  });
});

describe('skillBreakdown', () => {
  it('uses the newest completed session that has results', () => {
    const older = session({ created_at: daysAgo(5) });
    const newer = session({ created_at: daysAgo(1) });
    const noResults = session({ created_at: daysAgo(0.5) });
    const results = {
      [older.id]: { speech: 50 },
      [newer.id]: { speech: 84, body_language: 78, content: 87 },
    };
    const out = skillBreakdown([older, newer, noResults], results);
    expect(out.session.id).toBe(newer.id);
    expect(out.scores.map((s) => s.score)).toEqual([84, 78, null, 87]);
  });

  it('returns null with no completed analysis', () => {
    expect(skillBreakdown([session({ status: 'processing' })], {})).toBeNull();
  });
});

describe('coachingInsight', () => {
  it('needs at least two valid reports', () => {
    expect(coachingInsight([session()])).toBeNull();
  });

  it('reports the category that changed most', () => {
    const latest = session({ created_at: daysAgo(1) });
    const prev = session({ created_at: daysAgo(3) });
    const results = { [latest.id]: { speech: 90, body_language: 60 }, [prev.id]: { speech: 70, body_language: 65 } };
    const insight = coachingInsight([latest, prev], results);
    expect(insight.tone).toBe('up');
    expect(insight.title).toContain('speech & vocal delivery');
    expect(insight.text).toContain('20 points');
  });

  it('falls back to the overall score', () => {
    const insight = coachingInsight([
      session({ overall_score: 60, created_at: daysAgo(1) }),
      session({ overall_score: 70, created_at: daysAgo(2) }),
      session({ overall_score: 80, created_at: daysAgo(3) }),
    ]);
    expect(insight).toMatchObject({ tone: 'down' });
    expect(insight.text).toContain('15 points below');
  });
});

describe('reportReadyNotice', () => {
  it('shows the newest report completed in the last 24 hours', () => {
    const a = session({ report_completed_at: new Date(NOW - 2 * 3_600_000).toISOString() });
    const b = session({ report_completed_at: new Date(NOW - 60_000).toISOString() });
    const old = session({ report_completed_at: daysAgo(2) });
    expect(reportReadyNotice([a, b, old], NOW).id).toBe(b.id);
    expect(reportReadyNotice([old], NOW)).toBeNull();
  });
});

describe('formatting', () => {
  it('formats relative time', () => {
    expect(relativeTime(NOW - 10_000, NOW)).toBe('just now');
    expect(relativeTime(NOW - 120_000, NOW)).toBe('2 minutes ago');
    expect(relativeTime(NOW - 3_600_000, NOW)).toBe('1 hour ago');
    expect(relativeTime(NOW - 3 * 86_400_000, NOW)).toBe('3 days ago');
  });

  it('formats practice time', () => {
    expect(formatPracticeTime(0)).toEqual({ value: '0', unit: 'min' });
    expect(formatPracticeTime(1500)).toEqual({ value: '25', unit: 'min' });
    expect(formatPracticeTime(6480)).toEqual({ value: '1.8', unit: 'hrs' });
  });

  it('formats changes', () => {
    expect(formatChange(null)).toBeNull();
    expect(formatChange(0)).toBe('No change');
    expect(formatChange(6, ' points')).toBe('+6 points');
    expect(formatChange(-2)).toBe('−2');
  });
});
