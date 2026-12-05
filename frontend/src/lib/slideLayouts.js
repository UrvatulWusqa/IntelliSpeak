// Switching a slide's layout carries its content over (spec 6.13). The new
// layout_data starts from the slide's bullets, which every layout keeps as a
// plain summary.
import { DEFAULT_SIGN_OFF, defaultSubtitle } from './slideDesign';

// Field limits (spec 6.13, the database checks the same).
export const LIMITS = { subtitle: 80, quote: 120, label: 40, cta: 60, sign_off: 40, heading: 30, item: 70, bullet: 90 };

// Shortens at a word boundary with an ellipsis, like the backend's cut().
export function cut(text, limit) {
  const clean = (text || '').split(/\s+/).filter(Boolean).join(' ');
  const chars = Array.from(clean);
  if (chars.length <= limit) return clean;
  let room = chars.slice(0, limit - 1).join('');
  if (room.includes(' ')) room = room.slice(0, room.lastIndexOf(' '));
  return `${room.replace(/[\s,;:.\-–—]+$/, '')}…`;
}

export function switchLayout(slide, to, ctx = {}) {
  const bullets = (slide.bullets || []).filter((b) => b.trim());
  switch (to) {
    case 'two_column': {
      const half = Math.ceil(bullets.length / 2);
      const column = (items) => ({ heading: '', items: items.slice(0, 3).map((b) => cut(b, LIMITS.item)) });
      return { left: column(bullets.slice(0, half)), right: column(bullets.slice(half)) };
    }
    case 'statement':
      return bullets.length ? { quote: cut(bullets[0], LIMITS.quote) } : {};
    case 'closing':
      return {
        ...(bullets.length ? { cta: cut(bullets[bullets.length - 1], LIMITS.cta) } : {}),
        sign_off: DEFAULT_SIGN_OFF,
      };
    case 'title': {
      const subtitle = cut(defaultSubtitle(ctx), LIMITS.subtitle);
      return subtitle ? { subtitle } : {};
    }
    default: // points and section use the bullets and title as they are
      return {};
  }
}
