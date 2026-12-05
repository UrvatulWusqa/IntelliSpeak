import { describe, expect, it } from 'vitest';
import { editorLayout, usesDrawer } from './editorLayout';

describe('editorLayout', () => {
  it.each([
    [1568, 'wide'], [1280, 'wide'], [1279, 'medium'], [1042, 'medium'], [1024, 'medium'],
    [1023, 'narrow'], [717, 'narrow'], [640, 'narrow'], [639, 'phone'], [350, 'phone'], [0, 'wide'],
  ])('%i px is %s', (width, mode) => {
    expect(editorLayout(width)).toBe(mode);
  });

  it('only narrow screens and phones use the drawer', () => {
    expect(['wide', 'medium', 'narrow', 'phone'].map(usesDrawer)).toEqual([false, false, true, true]);
  });
});
