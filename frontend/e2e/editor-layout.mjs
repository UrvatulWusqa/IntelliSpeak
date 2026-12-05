// Layout check for the editor (M2-4): screenshots at six sizes with the AI chat
// closed and open, plus checks for sideways scrolling, clipped controls, where
// the chat sits, and the drawer's keyboard behaviour.
//
// Every Supabase and API call is answered here with sample data, and the app
// is pointed at fake hosts, so nothing reaches a real project.
//
//   1. VITE_SUPABASE_URL=https://mock.supabase.test VITE_SUPABASE_ANON_KEY=mock \
//      VITE_API_BASE_URL=https://api.mock.test npx vite --port 5199 --strictPort
//   2. node e2e/editor-layout.mjs            (screenshots go to e2e/screenshots/)
//
// Uses the installed Microsoft Edge (channel msedge); no browser download.

import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/', import.meta.url));
const USER = '11111111-1111-4111-8111-111111111111';
const DECK = '22222222-2222-4222-8222-222222222222';

const SIZES = [
  { name: '1920', width: 1920, height: 1080 },
  { name: '1366', width: 1366, height: 768 },
  { name: '1024', width: 1024, height: 768 },
  { name: '820', width: 820, height: 1180 },
  { name: '390', width: 390, height: 844, mobile: true },
  { name: '1366-at-200pct', width: 683, height: 384, scale: 2 }, // a 1366 x 768 screen at 200% zoom
];

// -- Sample data ------------------------------------------------------------------

const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
const far = Math.floor(Date.now() / 1000) + 30 * 86400;
const user = { id: USER, aud: 'authenticated', role: 'authenticated', email: 'student@example.com',
  app_metadata: {}, user_metadata: {}, created_at: '2026-11-01T00:00:00Z' };
const token = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: USER, exp: far, role: 'authenticated', aud: 'authenticated' })}.sig`;
const session = { access_token: token, refresh_token: 'mock', token_type: 'bearer', expires_in: 30 * 86400, expires_at: far, user };

const SCRIPT = 'Think about the last time you checked your phone in bed. One video turns into ten, and suddenly it is '
  + 'past two in the morning. So, quick show of hands: who has done this in the last week? Studies of students find '
  + 'the same pattern. The later we scroll, the later we sleep. And it does not stop at night. During the day, every '
  + 'notification pulls our attention away. Put those together, and you get tired students who find it harder to '
  + 'concentrate in class.';

const slide = (position, title, layout, extra = {}) => ({
  id: `33333333-3333-4333-8333-${String(position).padStart(12, '0')}`, presentation_id: DECK, position, title,
  bullets: ['Late-night scrolling delays sleep', 'Notifications break focus during study', 'Less sleep makes attention worse the next day'],
  script: SCRIPT, talking_points: ['Ask: who scrolled in bed?', 'Later scrolling, later sleep', 'Notifications break focus'],
  points_stale: false, layout, layout_data: {}, word_count: 98, ...extra,
});

const SLIDES = [
  slide(1, 'Scrolling into the night', 'title', { layout_data: { subtitle: 'Classmates · 8 min' } }),
  slide(2, 'How students use social media', 'points'),
  slide(3, 'What the research says', 'points'),
  slide(4, 'Sleep and attention', 'points'),
  slide(5, 'The comparison trap', 'two_column', { layout_data: {
    left: { heading: 'What we see', items: ['Highlight reels', 'Perfect bodies'] },
    right: { heading: 'What is real', items: ['Edited photos', 'Ordinary days'] } } }),
  slide(6, 'It is not all negative', 'statement', { layout_data: { quote: 'Used on purpose, social media can connect us.', label: 'Key idea' } }),
  slide(7, 'Habits that help', 'points'),
  slide(8, 'What the university can do', 'points'),
  slide(9, 'Try one small change', 'points'),
  slide(10, 'Your one change this week', 'closing', { layout_data: { cta: 'Put your phone outside the bedroom tonight', sign_off: 'Thank you · Questions?' } }),
];

const DECK_ROW = { id: DECK, user_id: USER, title: 'Social media and student mental health', status: 'ready', source: 'ai',
  theme: 'indigo', topic: 'Social media and student mental health', audience: 'Classmates', duration_min: 8, goal: 'inform',
  tone: 'conversational', slide_count: 10, est_seconds: 470, updated_at: '2026-12-04T10:00:00Z', created_at: '2026-12-04T09:00:00Z' };

const MESSAGES = [
  { id: 'm1', role: 'user', content: 'Can the last line sound less formal? My audience is first-year students.',
    selection: null, proposal: null, proposal_state: null, created_at: '2026-12-04T10:01:00Z' },
  { id: 'm2', role: 'assistant', content: 'Here is a more casual ending.', selection: null, created_at: '2026-12-04T10:01:02Z',
    proposal: { field: 'script', before: 'Put those together, and you get tired students who find it harder to concentrate in class.',
      after: 'Add it all up and, honestly, that is why the 9 AM lecture feels so hard.' }, proposal_state: 'pending' },
];

const PROFILE = { id: USER, full_name: 'Sample Student', role: 'student', skill_level: 'beginner', presentation_goals: [],
  practice_reminders: false, cooldown_minutes: 0, concise_cues: false };

const USAGE = {
  generation: { used: 1, limit: 5, resets_at: '2026-12-06T08:00:00Z' },
  refine: { used: 3, limit: 15, resets_at: '2026-12-06T08:00:00Z' },
};

function restReply(table, url, wantsObject) {
  const rows = {
    profiles: [PROFILE],
    presentations: [DECK_ROW],
    presentation_slides: SLIDES,
    refine_messages: url.searchParams.get('slide_id') === `eq.${SLIDES[3].id}` ? MESSAGES : [],
  }[table] ?? [];
  return wantsObject ? rows[0] ?? null : rows;
}

async function mockBackends(context) {
  await context.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body),
      headers: { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' } });
    if (request.method() === 'OPTIONS' && url.hostname.endsWith('mock.test')) return json({});
    if (url.hostname === 'mock.supabase.test') {
      if (url.pathname === '/auth/v1/user') return json(user);
      if (url.pathname.startsWith('/auth/v1/token')) return json(session);
      const rest = url.pathname.match(/^\/rest\/v1\/([a-z_]+)$/);
      if (rest) return json(restReply(rest[1], url, (request.headers().accept || '').includes('vnd.pgrst.object')));
      return json(null);
    }
    if (url.hostname === 'api.mock.test') {
      if (url.pathname === '/api/content/usage') return json(USAGE);
      return json({});
    }
    if (url.hostname === 'localhost') return route.continue();
    return route.abort(); // fonts or anything else outside: never leaves the machine
  });
}

// -- Checks ---------------------------------------------------------------------------

async function layoutFacts(page) {
  return page.evaluate(() => {
    const vw = document.documentElement.clientWidth;
    const box = (el) => el && el.getBoundingClientRect();
    const editorPage = document.querySelector('.editor-page');
    const main = box(document.querySelector('.editor-main'));
    const drawer = document.querySelector('dialog.chat-drawer');
    const panel = box(document.querySelector('.refine-panel'));
    // Visible elements whose box runs past the right edge of the window (nothing inside the
    // slide canvas, which is scaled down with a transform and clipped by its frame).
    const clipped = [...document.querySelectorAll('.editor-page *, .topbar *')]
      .filter((el) => !el.closest('.slide-canvas') && el.getClientRects().length)
      .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > vw + 1; })
      .map((el) => `${el.tagName.toLowerCase()}.${[...el.classList].join('.')}`);
    return {
      mode: [...(editorPage?.classList || [])].find((c) => c.startsWith('mode-')),
      sideScroll: document.documentElement.scrollWidth > vw,
      clipped: [...new Set(clipped)].slice(0, 8),
      drawerOpen: Boolean(drawer?.open),
      chatPlace: !panel ? 'closed'
        : drawer?.open ? (Math.abs(panel.right - vw) < 2 ? 'drawer, right edge' : 'drawer, misplaced')
          : main && panel.left >= main.right ? 'right of the editor' : 'NOT on the right',
      previewRatio: (() => { const f = box(document.querySelector('.slide-frame')); return f ? +(f.width / f.height).toFixed(3) : null; })(),
    };
  });
}

async function openChat(page, mode) {
  if (mode === 'mode-phone') {
    await page.getByRole('button', { name: 'More options for this presentation' }).click();
    await page.getByRole('menuitem', { name: 'Refine with AI' }).click();
  } else {
    await page.getByRole('button', { name: 'Refine with AI' }).click();
  }
  await page.waitForSelector('.refine-panel .chat-assistant');
  await page.waitForTimeout(350); // drawer animation
}

async function drawerKeyboard(page, mode) {
  const inside = () => page.evaluate(() => Boolean(document.activeElement?.closest('dialog.chat-drawer')));
  const results = { focusMovesIn: await inside() };
  let stays = true;
  for (let i = 0; i < 12; i += 1) {
    await page.keyboard.press('Tab');
    stays = stays && (await inside());
  }
  for (let i = 0; i < 12; i += 1) {
    await page.keyboard.press('Shift+Tab');
    stays = stays && (await inside());
  }
  results.focusStaysInside = stays;
  await page.keyboard.press('Escape');
  await page.waitForTimeout(100);
  results.escCloses = !(await page.evaluate(() => document.querySelector('dialog.chat-drawer')?.open));
  results.focusReturnsTo = await page.evaluate(() => document.activeElement?.getAttribute('aria-label') || document.activeElement?.textContent.trim());
  results.expected = mode === 'mode-phone' ? 'More options for this presentation' : 'Refine with AI';
  return results;
}

// -- Run ------------------------------------------------------------------------------

mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch({ channel: 'msedge' });
const report = [];
let failures = 0;

for (const size of SIZES) {
  const context = await browser.newContext({
    viewport: { width: size.width, height: size.height }, deviceScaleFactor: size.scale || 1,
    isMobile: Boolean(size.mobile), hasTouch: Boolean(size.mobile), reducedMotion: 'no-preference',
  });
  await mockBackends(context);
  await context.addInitScript(([key, value]) => {
    if (sessionStorage.getItem('layout-test-seeded')) return;
    sessionStorage.setItem('layout-test-seeded', '1');
    localStorage.setItem('intellispeak.rememberMe', '1');
    localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 10 * 86400000));
    localStorage.setItem(key, value);
    sessionStorage.setItem('intellispeak.refineOpen', '0');
  }, ['sb-mock-auth-token', JSON.stringify(session)]);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));

  await page.goto(`${BASE}/presentations/${DECK}?slide=4`);
  await page.waitForSelector('.editor-page .slide-frame');
  await page.waitForTimeout(300);

  const closed = await layoutFacts(page);
  await page.screenshot({ path: `${OUT}editor-${size.name}-chat-closed.png` });

  await openChat(page, closed.mode);
  const open = await layoutFacts(page);
  await page.screenshot({ path: `${OUT}editor-${size.name}-chat-open.png` });

  let keyboard = null;
  if (open.drawerOpen) keyboard = await drawerKeyboard(page, open.mode);
  else if (size.name === '1920') {
    // The chat stays put while the editor scrolls.
    await page.mouse.wheel(0, 900);
    await page.waitForTimeout(300);
    const top = await page.evaluate(() => Math.round(document.querySelector('.refine-panel').getBoundingClientRect().top));
    await page.screenshot({ path: `${OUT}editor-${size.name}-chat-open-scrolled.png` });
    keyboard = { stickyTopAfterScroll: top };
  }

  const problems = [];
  for (const [state, facts] of [['closed', closed], ['open', open]]) {
    if (facts.sideScroll) problems.push(`${state}: sideways scroll`);
    if (facts.clipped.length) problems.push(`${state}: cut off ${facts.clipped.join(', ')}`);
    if (facts.previewRatio && Math.abs(facts.previewRatio - 16 / 9) > 0.01) problems.push(`${state}: preview ratio ${facts.previewRatio}`);
  }
  if (!/right/.test(open.chatPlace) || /NOT|misplaced/.test(open.chatPlace)) problems.push(`chat: ${open.chatPlace}`);
  if (keyboard?.expected && (!keyboard.focusMovesIn || !keyboard.focusStaysInside || !keyboard.escCloses
    || keyboard.focusReturnsTo !== keyboard.expected)) problems.push(`drawer keyboard: ${JSON.stringify(keyboard)}`);
  if (errors.length) problems.push(`page errors: ${errors.join(' | ')}`);
  failures += problems.length;
  report.push({ size: `${size.width}x${size.height}${size.scale ? ` @${size.scale}x` : ''}`, mode: closed.mode,
    chat: open.chatPlace, keyboard, problems });
  await context.close();
}

await browser.close();
console.log(JSON.stringify(report, null, 2));
process.exit(failures ? 1 : 0);
