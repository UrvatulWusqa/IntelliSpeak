// Lays out one slide from its theme and layout recipe (spec 6.13). Mirrors
// backend/app/services/content/slide_design.py; both are checked against
// shared/slide-design/compose-cases.json, so the preview matches the export.
import themesFile from '../../../shared/slide-design/themes.json';
import { DESIGN, charWidth, em, fitList, fitPill, fitText, textHeight } from './slideFit';

const WAVE = [0.45, 0.8, 0.55, 1.0, 0.6, 0.35];
export const DEFAULT_SIGN_OFF = 'Thank you · Questions?';
export const THEMES = themesFile.themes;
export const LAYOUTS = DESIGN.order.map((key) => ({ key, name: DESIGN.layouts[key].name }));

export const r2 = (x) => Math.floor(x * 100 + 0.5) / 100;
const colour = (theme, token) => (token.startsWith('#') ? token : theme[token]);
const pad2 = (n) => String(n).padStart(2, '0');
// Column items as lines; blank ones (left while typing) are skipped.
const lines = (items) => (items || []).filter((i) => i.trim()).join('\n');

export function defaultSubtitle(ctx) {
  return ctx.audience && ctx.duration_min ? `${ctx.audience} · ${ctx.duration_min} min` : '';
}

export function slideTexts(layout, slide, ctx) {
  const data = slide.layout_data || {};
  const bullets = (slide.bullets || []).filter((b) => b.trim());
  const title = slide.title || '';
  switch (layout) {
    case 'title':
      return { title, subtitle: data.subtitle || defaultSubtitle(ctx) };
    case 'section':
      return { number: pad2(ctx.section_number ?? 1), title };
    case 'points':
      return { number: pad2(ctx.position ?? 1), title, items: bullets.slice(0, 5) };
    case 'two_column': {
      const left = data.left || {};
      const right = data.right || {};
      return {
        title,
        leftHeading: left.heading || '', leftItems: lines(left.items),
        rightHeading: right.heading || '', rightItems: lines(right.items),
      };
    }
    case 'statement':
      return { mark: '“', quote: data.quote || bullets[0] || '', label: data.label || '' };
    case 'closing':
      return { title, cta: data.cta || bullets[bullets.length - 1] || '', signOff: data.sign_off || DEFAULT_SIGN_OFF };
    default:
      throw new Error(`unknown layout ${layout}`);
  }
}

function wave(shape, fill) {
  const bar = shape.w / 11;
  return WAVE.map((part, i) => {
    const h = shape.h * part;
    return { type: 'rect', x: r2(shape.x + i * 2 * bar), y: r2(shape.y + (shape.h - h) / 2), w: r2(bar), h: r2(h), fill, radius: r2(bar / 2) };
  });
}

function textEl(role, box, text, size, theme, o = {}) {
  return {
    type: 'text', role,
    x: r2(o.x ?? box.x), y: r2(o.y ?? box.y), w: r2(o.w ?? box.w), h: r2(o.h ?? box.h),
    text, color: colour(theme, o.color ?? box.color), size, weight: o.weight ?? box.weight,
    valign: o.valign ?? box.valign ?? 'top', align: o.align ?? 'left',
  };
}

// { background, elements, overflow }: everything needed to draw the slide.
export function compose(themeKey, layout, slide, ctx = {}) {
  const theme = THEMES[themeKey] || THEMES.indigo;
  const recipe = DESIGN.layouts[layout];
  const texts = slideTexts(layout, slide, ctx);
  const elements = [];
  const overflow = [];

  for (const shape of recipe.shapes || []) {
    const fill = colour(theme, shape.fill);
    if (shape.type === 'wave') elements.push(...wave(shape, fill));
    else elements.push({ type: 'rect', x: shape.x, y: shape.y, w: shape.w, h: shape.h, fill, radius: shape.radius ?? 0 });
  }

  for (const [role, box] of Object.entries(recipe.text || {})) {
    const text = texts[role] || '';
    if (!text.trim()) continue;
    const { size, overflow: over } = fitText(box, text);
    if (over) overflow.push(role);
    elements.push(textEl(role, box, text, size, theme));
  }

  for (const [role, box] of Object.entries(recipe.list || {})) {
    const items = texts[role] || [];
    if (!items.length) continue;
    const { size, overflow: over } = fitList(box, items);
    if (over) overflow.push(role);
    const unit = em(size);
    const line = unit * DESIGN.lineHeight;
    const { marker } = box;
    const d = marker.diameter * unit;
    let y = box.y;
    items.forEach((item, i) => {
      const h = textHeight(item, box.w - box.indent, size, box.weight);
      const my = y + (line - d) / 2;
      elements.push({ type: 'oval', x: r2(box.x), y: r2(my), w: r2(d), h: r2(d), fill: colour(theme, marker.fill) });
      elements.push(textEl('itemNumber', box, String(i + 1), Math.floor(size * marker.scale + 0.5), theme, {
        x: box.x, y: my, w: d, h: d, valign: 'middle', align: 'center', color: marker.color, weight: marker.weight,
      }));
      elements.push(textEl('item', box, item, size, theme, { x: box.x + box.indent, y, w: box.w - box.indent, h, valign: 'top' }));
      y += h + box.gap * unit;
    });
  }

  for (const [role, box] of Object.entries(recipe.pill || {})) {
    const text = texts[role] || '';
    if (!text.trim()) continue;
    const { size, overflow: over } = fitPill(box, text);
    if (over) overflow.push(role);
    const width = Math.min(box.w, Array.from(text).length * em(size) * charWidth(box.weight) + 2 * box.padX);
    elements.push({ type: 'rect', x: box.x, y: box.y, w: r2(width), h: box.h, fill: colour(theme, box.fill), radius: r2(box.h / 2) });
    elements.push(textEl(role, box, text, size, theme, { x: box.x + box.padX, w: width - 2 * box.padX, valign: 'middle', align: 'center' }));
  }

  return { background: colour(theme, recipe.background), elements, overflow };
}

// Per-slide context: position, section number, and the deck's audience and length.
export function deckContexts(slides, deck) {
  let sections = 0;
  return slides.map((s, i) => {
    if (s.layout === 'section') sections += 1;
    return { position: i + 1, section_number: Math.max(1, sections), audience: deck.audience, duration_min: deck.duration_min };
  });
}
