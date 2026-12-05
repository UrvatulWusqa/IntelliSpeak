import { describe, expect, it } from 'vitest';
import fitCases from '../../../shared/slide-design/fit-cases.json';
import composeCases from '../../../shared/slide-design/compose-cases.json';
import { countLines, fitSize } from './slideFit';
import { compose, deckContexts } from './slideDesign';

// The same cases as backend/tests/test_slide_design.py: the preview must match the export.
describe('fitSize', () => {
  it.each(fitCases.fit.map((c) => [`${c.layout}.${c.field}`, c]))('%s', (_, c) => {
    expect(fitSize(c.layout, c.field, c.content)).toEqual(c.expected);
  });
});

describe('countLines', () => {
  it.each(fitCases.lines.map((c, i) => [i, c]))('case %i', (_, c) => {
    expect(countLines(c.text, c.width, c.size, c.weight)).toBe(c.expected);
  });
});

describe('compose', () => {
  it.each(composeCases.cases.map((c) => [`${c.theme} ${c.layout}`, c]))('%s', (_, c) => {
    expect(compose(c.theme, c.layout, c.slide, c.ctx)).toEqual(c.expected);
  });

  it('numbers sections in order', () => {
    const slides = [{ layout: 'title' }, { layout: 'section' }, { layout: 'points' }, { layout: 'section' }];
    expect(deckContexts(slides, {}).map((c) => c.section_number)).toEqual([1, 1, 1, 2]);
  });
});
