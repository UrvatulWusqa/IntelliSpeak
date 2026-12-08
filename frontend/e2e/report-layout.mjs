// Layout check for the Module 4 pages (spec 10.4, phase 9): the Upload page and
// every report state at 1920, 1366, 820 and 390 px wide and at 200% zoom, with a
// screenshot each and the same checks as layout-check.mjs: sideways scrolling,
// content cut off at the right edge, controls smaller than 24 x 24 px (WCAG 2.2
// target size) and page errors. The report tabs scroll sideways on purpose at
// narrow widths, so tabs past the edge don't count as cut off.
//
//   1. backend/.venv/Scripts/python.exe frontend/e2e/make-test-videos.py   (the fixtures)
//   2. Start the app as for report-flow.mjs (port 5199, mock hosts)
//   3. node e2e/report-layout.mjs          (screenshots go to e2e/screenshots/layout-m4/)

import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { id, makeDb, mock, session } from './report-mock.mjs';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/layout-m4/', import.meta.url));
const WEBM = fileURLToPath(new URL('./fixtures/talk.webm', import.meta.url));
mkdirSync(OUT, { recursive: true });

const SIZES = [
  { name: '1920', width: 1920, height: 1080 },
  { name: '1366', width: 1366, height: 768 },
  { name: '820', width: 820, height: 1180 },
  { name: '390', width: 390, height: 844, mobile: true },
  { name: '1366-at-200pct', width: 683, height: 384, scale: 2 }, // a 1366 x 768 screen at 200% zoom
];

const PAGES = [
  { name: 'upload-empty', path: '/upload', ready: (p) => p.getByText('Drop your presentation video here'),
    usage: { runner: 'modal', used: 115, limit: 120, resets_at: '2027-01-01T00:00:00Z' } },
  { name: 'upload-form', path: '/upload', ready: (p) => p.getByText('0:05 ·'),
    before: (p) => p.locator('input[type=file]').setInputFiles(WEBM) },
  { name: 'upload-paused', path: '/upload', ready: (p) => p.getByText('Analysis is paused until 1 January'),
    usage: { runner: 'modal', used: 120, limit: 120, resets_at: '2027-01-01T00:00:00Z' } },
  { name: 'report-speech', path: `/reports/${id(1)}`, ready: (p) => p.getByRole('heading', { name: 'Key metrics' }) },
  { name: 'report-overview', path: `/reports/${id(1)}?tab=overview`, ready: (p) => p.getByRole('tabpanel') },
  { name: 'report-coming-soon', path: `/reports/${id(1)}?tab=body`, ready: (p) => p.getByRole('tabpanel') },
  { name: 'report-deleted-media', path: `/reports/${id(2)}`, ready: (p) => p.getByRole('heading', { name: 'Key metrics' }) },
  { name: 'report-processing', path: `/reports/${id(3)}`, ready: (p) => p.getByText('Transcribing speech').first() },
  { name: 'report-retry', path: `/reports/${id(4)}`, ready: (p) => p.getByRole('button', { name: /Retry analysis/ }) },
  { name: 'report-no-speech', path: `/reports/${id(5)}`, ready: (p) => p.getByRole('tabpanel') },
  { name: 'dashboard', path: '/dashboard', ready: (p) => p.getByRole('heading', { level: 1 }) },
];

const facts = (page) => page.evaluate(() => {
  const vw = document.documentElement.clientWidth;
  const visible = (el) => el.getClientRects().length && !el.closest('.sr-only, .report-tabs');
  const name = (el) => `${el.tagName.toLowerCase()}${el.className && typeof el.className === 'string' ? `.${el.className.trim().split(/\s+/).join('.')}` : ''}`
    + (el.getAttribute('aria-label') ? `[${el.getAttribute('aria-label')}]` : el.textContent.trim() ? ` "${el.textContent.trim().slice(0, 24)}"` : '');
  const clipped = [...document.querySelectorAll('.app-shell *')].filter(visible)
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > vw + 1; }).map(name);
  const small = [...document.querySelectorAll('.app-shell button, .app-shell select, .app-shell input:not([type=hidden]), .app-shell a.btn, .app-shell [role=menuitem], .app-shell [role=tab]')]
    .filter((el) => el.getClientRects().length && !el.closest('.sr-only')).filter((el) => el.type !== 'file')
    .filter((el) => { const r = (el.closest('label') ?? el).getBoundingClientRect(); return r.width > 0 && (r.width < 24 || r.height < 24); })
    .map(name);
  return { sideScroll: document.documentElement.scrollWidth > vw, clipped: [...new Set(clipped)].slice(0, 6),
    small: [...new Set(small)].slice(0, 6) };
});

const browser = await chromium.launch({ channel: 'msedge' });
let failures = 0;
const rows = [];

for (const size of SIZES) {
  for (const target of PAGES) {
    const context = await browser.newContext({
      viewport: { width: size.width, height: size.height }, deviceScaleFactor: size.scale || 1,
      isMobile: Boolean(size.mobile), hasTouch: Boolean(size.mobile),
    });
    const db = makeDb();
    db.usage = target.usage ?? null;
    await mock(context, db);
    await context.addInitScript(([key, value]) => {
      localStorage.setItem('intellispeak.rememberMe', '1');
      localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 10 * 86400000));
      localStorage.setItem(key, value);
    }, ['sb-mock-auth-token', JSON.stringify(session)]);
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', (e) => errors.push(e.message));
    const problems = [];
    try {
      await page.goto(`${BASE}${target.path}`);
      if (target.before) {
        await page.getByText('Drop your presentation video here').waitFor({ timeout: 20000 });
        await target.before(page);
      }
      await target.ready(page).first().waitFor({ timeout: 30000 });
      await page.waitForTimeout(300);
      const f = await facts(page);
      await page.screenshot({ path: `${OUT}${target.name}-${size.name}.png`, fullPage: true });
      if (f.sideScroll) problems.push('sideways scroll');
      if (f.clipped.length) problems.push(`cut off: ${f.clipped.join(', ')}`);
      if (f.small.length) problems.push(`under 24 px: ${f.small.join(', ')}`);
    } catch (e) {
      problems.push(`didn't load: ${e.message.split('\n')[0]}`);
      await page.screenshot({ path: `${OUT}${target.name}-${size.name}-FAILED.png`, fullPage: true }).catch(() => {});
    }
    if (errors.length) problems.push(`errors: ${errors.join(' | ')}`);
    failures += problems.length;
    rows.push(`${problems.length ? 'FAIL' : 'ok  '} ${size.name.padEnd(15)} ${target.name.padEnd(21)} ${problems.join('; ')}`);
    await context.close();
  }
}

await browser.close();
console.log(rows.join('\n'));
console.log(failures ? `${failures} problem(s)` : `All ${rows.length} page and size combinations passed`);
process.exit(failures ? 1 : 0);
