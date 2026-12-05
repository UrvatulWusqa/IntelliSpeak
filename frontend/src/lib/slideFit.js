// Text fitting for slide layouts (spec 6.13). Mirrors
// backend/app/services/content/slide_fit.py: text is measured by an average
// character width, so the preview and the exported .pptx choose the same font
// size. Both run shared/slide-design/fit-cases.json.
//
// Units: a 1,600 x 900 grid (1 unit = 1/120 inch), so 1 point = 5/3 units.
import design from '../../../shared/slide-design/layouts.json';

export const DESIGN = design;

export const em = (size) => size * 5 / 3;
const charWidth = (weight) => design.charWidth[String(weight)];
const length = (word) => Array.from(word).length; // code points, as Python's len()
const words = (text) => text.split(/\s+/).filter(Boolean);

export function maxChars(width, size, weight) {
  return Math.max(1, Math.floor(width / (em(size) * charWidth(weight))));
}

// Lines after greedy word wrap; each paragraph ("\n") starts a new line.
export function countLines(text, width, size, weight) {
  const limit = maxChars(width, size, weight);
  let total = 0;
  for (const paragraph of text.split('\n')) {
    let lines = 1;
    let used = 0;
    for (const word of words(paragraph)) {
      const n = length(word);
      if (used && used + 1 + n <= limit) {
        used += 1 + n;
        continue;
      }
      if (used) lines += 1;
      const extra = Math.floor((n - 1) / limit); // a word longer than a line breaks across lines
      lines += extra;
      used = n - extra * limit;
    }
    total += lines;
  }
  return total;
}

export const textHeight = (text, width, size, weight) =>
  countLines(text, width, size, weight) * em(size) * design.lineHeight;

export function fitText(box, text) {
  for (const size of box.sizes) {
    if (textHeight(text, box.w, size, box.weight) <= box.h) return { size, overflow: false };
  }
  return { size: box.sizes[box.sizes.length - 1], overflow: true };
}

export function listHeight(items, box, size) {
  const heights = items.map((item) => textHeight(item, box.w - box.indent, size, box.weight));
  return heights.reduce((a, b) => a + b, 0) + box.gap * em(size) * Math.max(0, items.length - 1);
}

export function fitList(box, items) {
  for (const size of box.sizes) {
    if (listHeight(items, box, size) <= box.h) return { size, overflow: false };
  }
  return { size: box.sizes[box.sizes.length - 1], overflow: true };
}

export function fitPill(box, text) {
  for (const size of box.sizes) {
    if (countLines(text, box.w - 2 * box.padX, size, box.weight) === 1) return { size, overflow: false };
  }
  return { size: box.sizes[box.sizes.length - 1], overflow: true };
}

// fitSize(layout, field, text) of spec 6.13.
export function fitSize(layout, field, content) {
  const recipe = design.layouts[layout];
  if (recipe.list?.[field]) return fitList(recipe.list[field], content);
  if (recipe.pill?.[field]) return fitPill(recipe.pill[field], content);
  return fitText(recipe.text[field], content);
}

export { charWidth };
