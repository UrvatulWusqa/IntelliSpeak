import { describe, expect, it } from 'vitest';
import { cut, switchLayout } from './slideLayouts';

const slide = { title: 'Sleep', bullets: ['Late-night scrolling delays sleep', 'Notifications break focus', 'Tired students focus less', ' '] };

describe('switchLayout', () => {
  it('to points or section keeps the bullets and needs no fields', () => {
    expect(switchLayout(slide, 'points')).toEqual({});
    expect(switchLayout(slide, 'section')).toEqual({});
  });

  it('to two columns splits the bullets in half with empty headings', () => {
    expect(switchLayout(slide, 'two_column')).toEqual({
      left: { heading: '', items: ['Late-night scrolling delays sleep', 'Notifications break focus'] },
      right: { heading: '', items: ['Tired students focus less'] },
    });
    const many = { bullets: ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'] };
    const out = switchLayout(many, 'two_column');
    expect([out.left.items.length, out.right.items.length]).toEqual([3, 3]);
  });

  it('to statement quotes the first bullet; to closing calls to action with the last', () => {
    expect(switchLayout(slide, 'statement')).toEqual({ quote: 'Late-night scrolling delays sleep' });
    expect(switchLayout(slide, 'closing')).toEqual({ cta: 'Tired students focus less', sign_off: 'Thank you · Questions?' });
    expect(switchLayout({ bullets: [] }, 'statement')).toEqual({});
  });

  it('to title uses the default subtitle', () => {
    expect(switchLayout(slide, 'title', { audience: 'Classmates', duration_min: 8 })).toEqual({ subtitle: 'Classmates · 8 min' });
    expect(switchLayout(slide, 'title', {})).toEqual({});
  });

  it('cuts carried-over text to the new limits', () => {
    const long = { bullets: ['word '.repeat(40)] };
    expect(Array.from(switchLayout(long, 'closing').cta).length).toBeLessThanOrEqual(60);
    expect(Array.from(switchLayout(long, 'two_column').left.items[0]).length).toBeLessThanOrEqual(70);
  });
});

describe('cut', () => {
  it('stops at a word and matches the backend', () => {
    // Same case as backend/tests/test_script_job.py::test_cut_stops_at_a_word_and_stays_within_the_limit
    const out = cut('Turn off notifications, set screen time limits, and hang out in person more often', 60);
    expect(out.startsWith('Turn off notifications, set screen time limits, and')).toBe(true);
    expect(out.endsWith('…') && Array.from(out).length <= 60).toBe(true);
    expect(cut('x'.repeat(100), 10)).toBe(`${'x'.repeat(9)}…`);
    expect(cut('  spaced   out  ', 60)).toBe('spaced out');
  });
});
