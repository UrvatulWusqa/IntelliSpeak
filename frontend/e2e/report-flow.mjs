// Report check (Module 4, M9): the Speech & Voice tab with sample results,
// tabs by keyboard and URL, playback from an observation, the deleted-recording
// state, live progress through Realtime, Retry, not found, the /reports
// redirect and the Dashboard links. Supabase (REST and the Realtime socket),
// the API and R2 are answered here, so nothing reaches a real project.
//
//   1. backend/.venv/Scripts/python.exe frontend/e2e/make-test-videos.py   (talk-1080p.mp4, 2:05, for playback)
//   2. Start the app as for editor-layout.mjs (port 5199, mock hosts)
//   3. node e2e/report-flow.mjs            (screenshots go to e2e/screenshots/)

import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { RESULT, USER, id, makeDb, mock, push, session } from './report-mock.mjs';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/', import.meta.url));
const facts = (page) => page.evaluate(() => {
  const vw = document.documentElement.clientWidth;
  const clipped = [...document.querySelectorAll('.page *')]
    .filter((el) => el.getClientRects().length && !el.closest('.sr-only') && !el.closest('.report-tabs'))
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > vw + 1; })
    .map((el) => `${el.tagName.toLowerCase()}.${[...el.classList].join('.')}`);
  return { sideScroll: document.documentElement.scrollWidth > vw, clipped: clipped.slice(0, 5) };
});

mkdirSync(OUT, { recursive: true });
const browser = await chromium.launch({ channel: 'msedge' });
let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`);
  if (!ok) failures += 1;
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function until(fn, ms = 5000) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await fn()) return true;
    await sleep(100);
  }
  return false;
}

async function open(size = { width: 1366, height: 900 }) {
  const context = await browser.newContext({ viewport: { width: size.width, height: size.height }, isMobile: Boolean(size.mobile),
    hasTouch: Boolean(size.mobile) });
  const db = makeDb();
  await mock(context, db);
  await context.addInitScript(([key, value]) => {
    localStorage.setItem('intellispeak.rememberMe', '1');
    localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 10 * 86400000));
    localStorage.setItem(key, value);
  }, ['sb-mock-auth-token', JSON.stringify(session)]);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  return { context, page, db, errors };
}

// 1. A complete report at desktop and phone widths.
for (const size of [{ name: '1366', width: 1366, height: 900 }, { name: '390', width: 390, height: 844, mobile: true }]) {
  const { context, page, errors } = await open(size);
  await page.goto(`${BASE}/reports/${id(1)}`);
  await page.getByRole('heading', { name: 'Key metrics' }).waitFor();
  const header = await page.locator('.report-header').innerText();
  check(header.includes('Sample talk 1') && /Uploaded recording · December 1, 2026 · 8 min 14 sec/.test(header), `${size.name}: header line`);
  check(header.includes('Speech only') && header.includes('84') && header.includes('Complete'), `${size.name}: score "Speech only" and Complete`);
  const tabs = await page.getByRole('tab').allInnerTexts();
  check(tabs.join('|') === 'Overview|Speech & Voice|Body Language|Facial Engagement|Content & Script', `${size.name}: five tabs`);
  check(await page.getByRole('tab', { name: 'Speech & Voice' }).getAttribute('aria-selected') === 'true', `${size.name}: Speech & Voice open by default`);
  const metrics = await page.locator('.metric-card').allInnerTexts();
  check(metrics.length === 5 && metrics[4].includes('Pace consistency') && metrics[4].includes('76%'), `${size.name}: five metric cards, pace consistency 76%`);
  check(metrics[1].includes('7 total') && metrics[1].includes('5 certain, 2 likely') && metrics[1].includes('Possible hesitations: 3')
    && metrics[1].includes('Estimated'), `${size.name}: filler split and hesitations`);
  check(await page.locator('.observation-list li').count() === 3, `${size.name}: three observations`);
  check((await page.locator('.observation-list li').first().innerText()).includes('00:03 · Strong pause'), `${size.name}: observation time and text`);
  check(await page.locator('.pace-bar').count() === 11 && await page.locator('.pace-bar.fastest').count() === 1, `${size.name}: 11 pace bars, one fastest`);
  check(await page.locator('.pace-chart table tbody tr').count() === 11, `${size.name}: hidden pace table`);
  const recs = await page.locator('.recommendation-list li').allInnerTexts();
  check(recs.length === 3 && recs[0].startsWith('01') && recs[0].includes('Practise: 2 exercises') && recs[0].includes('The power pause · Pause for emphasis'),
    `${size.name}: recommendations with exercise titles`);
  check(!recs[2].includes('Practise'), `${size.name}: no exercise link when there are none`);
  check((await page.locator('.alert-warning').innerText()).includes('background noise'), `${size.name}: quality banner`);
  const f = await facts(page);
  check(!f.sideScroll && !f.clipped.length, `${size.name}: no sideways scroll or clipping ${f.clipped.join(' ')}`);
  await page.screenshot({ path: `${OUT}report-${size.name}.png`, fullPage: true });
  if (size.mobile) {
    const tabView = () => page.evaluate(() => {
      const list = document.querySelector('.report-tabs');
      const tab = list.querySelector('[aria-selected="true"]');
      const l = list.getBoundingClientRect();
      const t = tab.getBoundingClientRect();
      return { inView: t.left >= l.left - 1 && t.right <= l.right + 1, wrap: document.querySelector('.report-tabs-wrap').className };
    });
    let v = await tabView();
    check(v.inView && v.wrap.includes('fade-right'), `390: tabs fade on the right with the active tab in view (${v.wrap})`);
    await page.getByRole('tab', { name: 'Speech & Voice' }).focus();
    await page.keyboard.press('End');
    await page.waitForTimeout(600); // smooth scroll
    v = await tabView();
    check(v.inView && v.wrap.includes('fade-left') && !v.wrap.includes('fade-right'), `390: Content & Script scrolls into view (${v.wrap})`);
    await page.screenshot({ path: `${OUT}report-390-tabs-end.png` });
  }
  check(!errors.length, `${size.name}: no page errors ${errors.join('; ')}`);
  await context.close();
}

// 2. Tabs: keyboard, URL, reload, Overview, switcher.
{
  const { context, page } = await open();
  await page.goto(`${BASE}/reports/${id(1)}`);
  await page.getByRole('tab', { name: 'Speech & Voice' }).focus();
  await page.keyboard.press('ArrowRight');
  check(new URL(page.url()).search === '?tab=body', 'tabs: arrow key moves to Body Language and the URL follows');
  check(await page.evaluate(() => document.activeElement?.textContent) === 'Body Language', 'tabs: focus moves with the selection');
  check((await page.getByRole('tabpanel').innerText()).includes('Coming with Module 5'), 'tabs: Body Language says Module 5');
  await page.reload();
  await page.getByRole('tabpanel').waitFor();
  check(await page.getByRole('tab', { name: 'Body Language' }).getAttribute('aria-selected') === 'true', 'tabs: reload keeps the tab');
  await page.keyboard.press('Tab');
  await page.getByRole('tab', { name: 'Body Language' }).focus();
  await page.keyboard.press('End');
  check((await page.getByRole('tabpanel').innerText()).includes('Coming with Module 7'), 'tabs: End opens Content & Script');
  await page.keyboard.press('Home');
  await page.getByText('What went well').waitFor();
  check((await page.getByRole('tabpanel').innerText()).includes('You kept a comfortable pace.'), 'tabs: Overview shows summary and strengths');
  await page.getByRole('button', { name: /Open Speech & Voice/ }).click();
  check(new URL(page.url()).search === '', 'tabs: Overview button opens Speech & Voice');
  await page.getByLabel('Open another report').selectOption(id(4));
  await page.waitForURL(`**/reports/${id(4)}`);
  await page.getByRole('heading', { name: 'Speech results aren’t available' }).waitFor();
  check(true, 'switcher: opens another report');
  await context.close();
}

// 3. Playback from an observation, 2 seconds early.
{
  const { context, page, db } = await open();
  await page.goto(`${BASE}/reports/${id(1)}`);
  await page.getByRole('button', { name: 'Play from 00:05' }).click();
  await page.locator('.recording-player video').waitFor();
  const at = await until(() => page.evaluate(() => {
    const v = document.querySelector('.recording-player video');
    return v && v.readyState >= 1 && v.currentTime >= 3.5 && v.currentTime < 4.5 ? v.currentTime : false;
  }), 8000);
  check(at, 'playback: video opens at 00:03.5 for an observation at 00:05.5');
  check(db.sent.filter((s) => s === 'GET /api/recordings/:1/playback').length === 1, 'playback: one link request');
  await page.getByRole('button', { name: 'Play from 00:07' }).click();
  const second = await until(() => page.evaluate(() => { const t = document.querySelector('.recording-player video').currentTime; return t >= 5.5 && t < 6.5; }), 5000);
  check(second, 'playback: a second play seeks without a new link');
  check(db.sent.filter((s) => s === 'GET /api/recordings/:1/playback').length === 1, 'playback: link reused');
  await page.screenshot({ path: `${OUT}report-playback.png` });
  await page.getByRole('button', { name: 'Close recording' }).click();
  check(await page.locator('.recording-player').count() === 0, 'playback: panel closes');
  await context.close();
}

// 4. Recording deleted after retention.
{
  const { context, page, db } = await open();
  await page.goto(`${BASE}/reports/${id(2)}`);
  await page.getByRole('heading', { name: 'Key metrics' }).waitFor();
  const buttons = page.locator('.observation-play');
  check(await buttons.count() === 3 && await buttons.evaluateAll((b) => b.every((x) => x.disabled)), 'deleted: play controls disabled');
  check((await page.locator('.observation-note').innerText()).includes('deleted after 14 days'), 'deleted: the reason is shown');
  check(!db.sent.some((s) => s.includes('playback')), 'deleted: no link requested');
  await context.close();
}

// 5. Live progress through Realtime, then the finished report.
{
  const { context, page, db } = await open();
  await page.goto(`${BASE}/reports/${id(3)}`);
  await page.getByText('Transcribing speech').waitFor();
  check(await page.getByRole('progressbar', { name: 'Analysis progress' }).getAttribute('aria-valuenow') === '40', 'processing: 40% shown');
  check(await page.getByRole('tab').count() === 0 && (await page.locator('.report-header').innerText()).includes('Processing'), 'processing: pill, no tabs yet');
  await until(() => db.sockets.some((s) => s.channels.some((c) => c.topic.includes(`report-session:${id(3)}`))));
  await page.screenshot({ path: `${OUT}report-processing.png` });
  push(db, { id: id(3), progress: 85, progress_label: 'Scoring' });
  check(await until(() => page.getByText('Scoring').isVisible()), 'processing: label updates live');
  check(await page.getByRole('progressbar', { name: 'Analysis progress' }).getAttribute('aria-valuenow') === '85', 'processing: progress updates live');
  push(db, { id: id(3), progress: 95, progress_label: 'Saving results' });
  check(await until(() => page.getByText('Saving results').isVisible()), 'processing: 95% shown');
  // The finish arrives with no Realtime event: the page reads the row again after 3 s.
  db.results[id(3)] = { status: 'completed', score: 84, metrics: RESULT, error_message: null, scoring_version: 'speech-v1' };
  Object.assign(db.sessions.find((x) => x.id === id(3)), { status: 'report_ready', progress: 100, progress_label: 'Report ready', overall_score: 84 });
  const stallStart = Date.now();
  check(await until(() => page.getByRole('heading', { name: 'Key metrics' }).isVisible(), 8000),
    `processing: a missed finish event is caught by the re-read (${((Date.now() - stallStart) / 1000).toFixed(1)} s)`);
  check((await page.locator('.report-header').innerText()).includes('Complete'), 'processing: pill becomes Complete');
  await context.close();
}

// 6. Failed: Retry while the audio is stored; no Retry for no speech.
{
  const { context, page, db } = await open();
  await page.goto(`${BASE}/reports/${id(4)}`);
  await page.getByRole('heading', { name: 'Speech results aren’t available' }).waitFor();
  check((await page.locator('.report-unavailable').innerText()).includes('Something went wrong'), 'failed: reason from the run');
  check((await page.locator('.report-header').innerText()).includes('Failed'), 'failed: pill');
  await page.screenshot({ path: `${OUT}report-failed.png` });
  await page.getByRole('button', { name: 'Retry analysis' }).click();
  await page.getByText('Waiting to start').waitFor();
  check(db.sent.includes('POST /api/recordings/:4/retry'), 'failed: Retry calls the API');
  check(await page.getByRole('progressbar', { name: 'Analysis progress' }).isVisible(), 'failed: progress shows after Retry');
  await page.goto(`${BASE}/reports/${id(5)}`);
  await page.getByRole('heading', { name: 'Speech results aren’t available' }).waitFor();
  check((await page.locator('.report-unavailable').innerText()).includes('enough speech'), 'no speech: reason shown');
  check(await page.getByRole('button', { name: 'Retry analysis' }).count() === 0, 'no speech: no Retry');
  await context.close();
}

// 7. Not found, /reports, Dashboard links.
{
  const { context, page, db } = await open();
  await page.goto(`${BASE}/reports/77777777-7777-4777-8777-999999999999`);
  check(await until(() => page.getByRole('heading', { name: 'We couldn’t find that report' }).isVisible()), 'not found: message');
  await page.goto(`${BASE}/reports`);
  await page.waitForURL(`**/reports/${id(5)}`);
  check(true, '/reports: opens the newest report');
  db.sessions = [];
  await page.goto(`${BASE}/reports`);
  check(await until(() => page.getByRole('heading', { name: 'No reports yet' }).isVisible()), '/reports: empty state');
  await context.close();
}
{
  const { context, page } = await open();
  await page.goto(`${BASE}/dashboard`);
  const job = page.locator('.job-list a', { hasText: 'Sample talk 3' });
  await job.waitFor();
  check(await job.getAttribute('href') === `/reports/${id(3)}`, 'dashboard: active analysis links to the report');
  check(await page.locator(`table a[href="/reports/${id(4)}"]`).count() === 1, 'dashboard: failed session links to the report');
  check(await page.locator(`table a[href="/reports/${id(3)}"]`).count() === 1, 'dashboard: processing session links to the report');
  await context.close();
}

await browser.close();
console.log(failures ? `\n${failures} check(s) failed` : '\nAll report checks passed');
process.exit(failures ? 1 : 0);
