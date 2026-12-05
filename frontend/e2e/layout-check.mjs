// Layout check for the Module 2 pages (spec 10.1, phase 8): every page at
// 1920, 1366, 820 and 390 px wide and at 200% zoom, with a screenshot each and
// checks for sideways scrolling, controls cut off at the right edge, controls
// smaller than 24 x 24 px (WCAG 2.2 target size), and page errors.
// editor-layout.mjs covers the editor's chat drawer in more depth.
//
// Start the app as for full-flow.mjs, then:  node e2e/layout-check.mjs

import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { Backend, signedInContext } from './mock-backend.mjs';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/layout/', import.meta.url));
mkdirSync(OUT, { recursive: true });

const SIZES = [
  { name: '1920', width: 1920, height: 1080 },
  { name: '1366', width: 1366, height: 768 },
  { name: '820', width: 820, height: 1180 },
  { name: '390', width: 390, height: 844, mobile: true },
  { name: '1366-at-200pct', width: 683, height: 384, scale: 2 }, // a 1366 x 768 screen at 200% zoom
];

const backend = new Backend();
const READY = backend.addDeck({}, 9, true);
const OUTLINE = backend.addDeck({ title: 'Why sleep matters for exams', status: 'outline' }, 7, false);
backend.addDeck({ title: 'Renewable energy in Pakistan', status: 'generating', job_progress: 45,
  job_label: 'Writing scripts and talking points' }, 8, false);
backend.jobs.clear();
// One area finished, so "Get 3 more" shows.
backend.tables.user_exercises.filter((e) => e.focus_area === 'filler_words').forEach((e) => { e.completed_at = '2026-12-05T09:00:00Z'; });

const PAGES = [
  { name: 'dashboard', path: '/dashboard', ready: '.next-step h2' },
  { name: 'presentations', path: '/presentations', ready: '.presentation-list' },
  { name: 'new', path: '/presentations/new', ready: '#topic' },
  { name: 'outline', path: `/presentations/${OUTLINE}/outline`, ready: '.outline-title' },
  { name: 'editor', path: `/presentations/${READY}?slide=2`, ready: '.slide-frame' },
  { name: 'import', path: '/presentations/import', ready: 'input[type=file]', state: 'attached' },
  { name: 'exercises', path: '/exercises', ready: '.focus-area h2' },
];

const facts = (page) => page.evaluate(() => {
  const vw = document.documentElement.clientWidth;
  const visible = (el) => el.getClientRects().length && !el.closest('.sr-only, .slide-canvas');
  const name = (el) => `${el.tagName.toLowerCase()}${el.className && typeof el.className === 'string' ? `.${el.className.trim().split(/\s+/).join('.')}` : ''}`
    + (el.getAttribute('aria-label') ? `[${el.getAttribute('aria-label')}]` : el.textContent.trim() ? ` "${el.textContent.trim().slice(0, 24)}"` : '');
  const clipped = [...document.querySelectorAll('.app-shell *')].filter(visible)
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > vw + 1; }).map(name);
  // Inline links inside running text are exempt from the target size rule. A
  // control inside its label is clicked through the whole label, so the label counts.
  const small = [...document.querySelectorAll('.app-shell button, .app-shell select, .app-shell input:not([type=hidden]), .app-shell a.btn, .app-shell [role=menuitem]')]
    .filter(visible).filter((el) => el.type !== 'file')
    .filter((el) => { const r = (el.closest('label') ?? el).getBoundingClientRect(); return r.width > 0 && (r.width < 24 || r.height < 24); })
    .map(name);
  return { sideScroll: document.documentElement.scrollWidth > vw, clipped: [...new Set(clipped)].slice(0, 6), small: [...new Set(small)].slice(0, 6) };
});

const browser = await chromium.launch({ channel: 'msedge' });
let failures = 0;
const rows = [];

for (const size of SIZES) {
  const context = await signedInContext(browser, backend, {
    viewport: { width: size.width, height: size.height }, deviceScaleFactor: size.scale || 1,
    isMobile: Boolean(size.mobile), hasTouch: Boolean(size.mobile),
  });
  const page = await context.newPage();
  for (const target of PAGES) {
    const errors = [];
    const onError = (e) => errors.push(e.message);
    page.on('pageerror', onError);
    await page.goto(`${BASE}${target.path}`);
    await page.locator(target.ready).first().waitFor({ state: target.state || 'visible', timeout: 20000 });
    await page.waitForTimeout(250);
    const f = await facts(page);
    await page.screenshot({ path: `${OUT}${target.name}-${size.name}.png`, fullPage: true });
    page.off('pageerror', onError);
    const problems = [];
    if (f.sideScroll) problems.push('sideways scroll');
    if (f.clipped.length) problems.push(`cut off: ${f.clipped.join(', ')}`);
    if (f.small.length) problems.push(`under 24 px: ${f.small.join(', ')}`);
    if (errors.length) problems.push(`errors: ${errors.join(' | ')}`);
    failures += problems.length;
    rows.push(`${problems.length ? 'FAIL' : 'ok  '} ${size.name.padEnd(15)} ${target.name.padEnd(13)} ${problems.join('; ')}`);
  }
  await context.close();
}

await browser.close();
console.log(rows.join('\n'));
console.log(failures ? `${failures} problem(s)` : `All ${rows.length} page and size combinations passed`);
process.exit(failures ? 1 : 0);
