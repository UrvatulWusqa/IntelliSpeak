// Import check (M2-5): upload a deck, read the summary, choose a script mode,
// import, then the imported deck in the editor with its slide image, while its
// script is written, and after slide images failed. Screenshots at desktop and
// phone sizes, plus checks for sideways scrolling and what was sent.
//
// Every Supabase and API call is answered here with sample data, so nothing
// reaches a real project. Start the app as for editor-layout.mjs, then:
//   node e2e/import-flow.mjs            (screenshots go to e2e/screenshots/)

import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/', import.meta.url));
const USER = '11111111-1111-4111-8111-111111111111';
const DECK = '44444444-4444-4444-8444-444444444444';
const IMPORT = '55555555-5555-4555-8555-555555555555';

const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
const far = Math.floor(Date.now() / 1000) + 30 * 86400;
const user = { id: USER, aud: 'authenticated', role: 'authenticated', email: 'student@example.com',
  app_metadata: {}, user_metadata: {}, created_at: '2026-11-01T00:00:00Z' };
const token = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: USER, exp: far, role: 'authenticated', aud: 'authenticated' })}.sig`;
const session = { access_token: token, refresh_token: 'mock', token_type: 'bearer', expires_in: 30 * 86400, expires_at: far, user };

const PROFILE = { id: USER, full_name: 'Sample Student', role: 'student', skill_level: 'beginner', presentation_goals: [],
  practice_reminders: false, cooldown_minutes: 0, concise_cues: false };
const USAGE = {
  generation: { used: 1, limit: 5, resets_at: '2026-12-06T08:00:00Z' },
  refine: { used: 3, limit: 15, resets_at: '2026-12-06T08:00:00Z' },
};
const ANALYZED = {
  import_id: IMPORT, slide_count: 14, notes_count: 9, converted: false,
  preview: [
    { position: 1, title: 'IntelliSpeak: AI coaching for presentations', kicker: 'FYP-I · MID EVALUATION',
      blocks: ['Mid evaluation', 'Final year project'], more_blocks: 0 },
    { position: 2, title: 'The problem', kicker: '02 · PROBLEM STATEMENT',
      blocks: ['01 · No feedback: Students rarely get feedback before they present.',
        '02 · No signal: Practice alone gives no signal.'], more_blocks: 0 },
    { position: 3, title: 'What we built', kicker: '',
      blocks: ['01 Script: AI script generation', '02 Practice: Live teleprompter', '03 Review: Video analysis',
        '04 Coach: Exercises', '05 Track: Progress', '06 Share: Export', '07 Import: Your deck', '08 Notes: Kept'],
      more_blocks: 2 },
  ],
};

const SLIDE_TITLES = ['IntelliSpeak: AI coaching for presentations', 'The problem', 'What we built', 'Architecture', 'Results so far'];
const slides = (withImages) => SLIDE_TITLES.map((title, i) => ({
  id: `66666666-6666-4666-8666-${String(i + 1).padStart(12, '0')}`, presentation_id: DECK, position: i + 1, title,
  bullets: i === 0 ? ['Mid evaluation', 'Final year project'] : ['Point one from the original slide', 'Point two'],
  script: '', talking_points: [], points_stale: false, layout: null, layout_data: null, word_count: 0,
  image_path: withImages ? `${USER}/${DECK}/${i + 1}.png` : null,
  speaker_notes: i < 3 ? `Original notes for slide ${i + 1}. Explain this slide in your own words.` : null,
}));

// One SVG "rendered slide" for every image request.
const SLIDE_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="1600" height="900" viewBox="0 0 1600 900">
  <rect width="1600" height="900" fill="#0b3d5c"/><rect x="0" y="820" width="1600" height="80" fill="#f2a900"/>
  <text x="120" y="380" font-family="Georgia" font-size="96" fill="#fff">IntelliSpeak</text>
  <text x="120" y="480" font-family="Georgia" font-size="48" fill="#cfe3f0">AI coaching for presentations</text></svg>`;

function state(scenario) {
  const deck = {
    id: DECK, user_id: USER, title: 'FYP Mid Evaluation IntelliSpeak', source: 'import', theme: 'indigo',
    topic: null, audience: null, goal: null, tone: null, duration_min: null, slide_count: 5, est_seconds: 0,
    original_path: `${USER}/${DECK}/original.pptx`, job_progress: 0, job_label: null, job_error: null,
    updated_at: '2026-12-05T10:00:00Z', created_at: '2026-12-05T10:00:00Z',
    status: 'needs_script', render_status: 'done',
  };
  if (scenario === 'generating') Object.assign(deck, { status: 'generating', job_progress: 30, job_label: 'Writing scripts and talking points', render_status: 'rendering', duration_min: 10 });
  if (scenario === 'failed') Object.assign(deck, { render_status: 'failed' });
  return { deck, slides: slides(scenario === 'done') };
}

async function mockBackends(context, scenario, sent) {
  const { deck, slides: rows } = state(scenario);
  await context.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' };
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body), headers: cors });
    if (request.method() === 'OPTIONS' && url.hostname.endsWith('mock.test')) return json({});
    if (url.hostname === 'mock.supabase.test') {
      if (url.pathname === '/auth/v1/user') return json(user);
      if (url.pathname.startsWith('/auth/v1/token')) return json(session);
      if (url.pathname.startsWith('/storage/v1/object/presentation-uploads/')) {
        sent.upload = { path: decodeURIComponent(url.pathname.replace('/storage/v1/object/presentation-uploads/', '')),
          type: request.headers()['content-type'] };
        return json({ Key: `presentation-uploads/${sent.upload.path}` });
      }
      if (request.method() === 'POST' && url.pathname.startsWith('/storage/v1/object/sign/slide-images/')) {
        sent.signed = (sent.signed || 0) + 1;
        return json({ signedURL: `/object/sign/slide-images/x.png?token=t${sent.signed}` });
      }
      if (url.pathname.startsWith('/storage/v1/object/sign/')) {
        return route.fulfill({ status: 200, contentType: 'image/svg+xml', body: SLIDE_SVG, headers: cors });
      }
      const rest = url.pathname.match(/^\/rest\/v1\/([a-z_]+)$/);
      if (rest) {
        const wantsObject = (request.headers().accept || '').includes('vnd.pgrst.object');
        const data = { profiles: [PROFILE], presentations: [deck], presentation_slides: rows }[rest[1]] ?? [];
        return json(wantsObject ? data[0] ?? null : data);
      }
      return json(null);
    }
    if (url.hostname === 'api.mock.test') {
      if (url.pathname === '/api/content/usage') return json(USAGE);
      if (url.pathname === '/api/content/imports/analyze') {
        sent.analyze = request.postDataJSON();
        return json(ANALYZED);
      }
      if (url.pathname === `/api/content/imports/${IMPORT}/commit`) {
        sent.commit = request.postDataJSON();
        return json({ presentation_id: DECK, status: 'generating', render_status: 'pending' }, 201);
      }
      if (request.method() === 'DELETE' && url.pathname === `/api/content/imports/${IMPORT}`) {
        sent.discarded = true;
        return route.fulfill({ status: 204, headers: cors });
      }
      return json({});
    }
    if (url.hostname === 'localhost') return route.continue();
    return route.abort();
  });
}

const facts = (page) => page.evaluate(() => {
  const vw = document.documentElement.clientWidth;
  const clipped = [...document.querySelectorAll('.page *')]
    .filter((el) => el.getClientRects().length && !el.closest('.sr-only'))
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

async function open(size, scenario) {
  const context = await browser.newContext({
    viewport: { width: size.width, height: size.height }, isMobile: Boolean(size.mobile), hasTouch: Boolean(size.mobile),
  });
  const sent = {};
  await mockBackends(context, scenario, sent);
  await context.addInitScript(([key, value]) => {
    localStorage.setItem('intellispeak.rememberMe', '1');
    localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 10 * 86400000));
    localStorage.setItem(key, value);
  }, ['sb-mock-auth-token', JSON.stringify(session)]);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  return { context, page, sent, errors };
}

for (const size of [{ name: '1366', width: 1366, height: 900 }, { name: '390', width: 390, height: 844, mobile: true }]) {
  // The import page, start to finish.
  const { context, page, sent, errors } = await open(size, 'done');
  await page.goto(`${BASE}/presentations/import`);
  await page.getByText('Drag your PowerPoint file here').waitFor();
  await page.screenshot({ path: `${OUT}import-${size.name}-choose.png`, fullPage: true });

  await page.locator('input[type=file]').setInputFiles({ name: 'notes.txt', mimeType: 'text/plain', buffer: Buffer.from('hi') });
  check(await page.getByText('Choose a .pptx file.').isVisible(), `${size.name}: a .txt file is refused before uploading`);

  await page.locator('input[type=file]').setInputFiles({
    name: 'FYP_Mid_Evaluation_IntelliSpeak.pptx',
    mimeType: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    buffer: Buffer.from('PK\u0003\u0004 sample'),
  });
  await page.getByText('14 slides · speaker notes on 9 of them').waitFor();
  check(/^1{8}-1{4}-4111-8111-1{12}\/[0-9a-f-]{36}\.pptx$/.test(sent.upload?.path || ''), `${size.name}: uploads to {user}/{uuid}.pptx`);
  check(sent.analyze?.original_name === 'FYP_Mid_Evaluation_IntelliSpeak.pptx', `${size.name}: analyze gets the file name`);
  check(await page.getByRole('radio', { name: /Write it with AI/ }).isChecked(), `${size.name}: AI is chosen by default`);
  check(await page.getByLabel('Talk length').inputValue() === '13', `${size.name}: talk length starts at 13 min for 14 slides`);
  await page.getByRole('button', { name: 'Preview the text we found' }).click();
  check(await page.getByText('02 · PROBLEM STATEMENT').isVisible(), `${size.name}: the preview shows the kicker`);
  check(await page.locator('.import-preview-blocks li').count() === 13, `${size.name}: the preview lists each block`);
  check(await page.getByText('…and 2 more').isVisible(), `${size.name}: the preview says how many blocks are left`);
  await page.getByLabel('Talk length').selectOption('10');
  await page.screenshot({ path: `${OUT}import-${size.name}-summary.png`, fullPage: true });
  const f1 = await facts(page);
  check(!f1.sideScroll && !f1.clipped.length, `${size.name}: summary fits (${JSON.stringify(f1)})`);

  await page.getByRole('button', { name: /^Import/ }).click();
  await page.waitForURL(`**/presentations/${DECK}`);
  check(JSON.stringify(sent.commit) === JSON.stringify({ title: 'FYP Mid Evaluation IntelliSpeak', script_mode: 'ai', duration_min: 10 }),
    `${size.name}: commit sends title, mode and length (${JSON.stringify(sent.commit)})`);

  // The deck in the editor, with its slide image (scenario "done").
  await page.locator('.slide-image img').waitFor();
  await page.waitForFunction(() => document.querySelector('.slide-image img')?.naturalWidth > 0);
  check(await page.getByRole('button', { name: /Write the script with AI/ }).isVisible(), `${size.name}: needs-script banner offers AI`);
  check(!(await page.locator('.layout-select').count()), `${size.name}: no layout menu for imported slides`);
  check(!(await page.locator('#slide-title, #slide-bullets').count()), `${size.name}: imported title and text are not editable`);
  check(await page.getByRole('heading', { name: 'From your file' }).isVisible(), `${size.name}: imported slide text shows as "From your file"`);
  check(await page.locator('#slide-script').isEditable(), `${size.name}: the script stays editable`);
  await page.getByText('Speaker notes from your file').click();
  await page.screenshot({ path: `${OUT}import-${size.name}-editor-image.png`, fullPage: true });
  const f2 = await facts(page);
  check(!f2.sideScroll, `${size.name}: editor has no sideways scroll`);
  check(!errors.length, `${size.name}: no page errors (${errors.join('; ')})`);
  await context.close();

  for (const scenario of ['generating', 'failed']) {
    const run = await open(size, scenario);
    await run.page.goto(`${BASE}/presentations/${DECK}`);
    if (scenario === 'generating') {
      await run.page.getByText('Writing your script').waitFor();
      check(!(await run.page.locator('.editor-grid').count()), `${size.name}: editor hidden while the script is written`);
      check(!(await run.page.getByRole('button', { name: /Export|Refine with AI/ }).count()), `${size.name}: no chat or export while the script is written`);
    } else {
      await run.page.getByText('Slide images couldn’t be made').waitFor();
      check(await run.page.locator('.slide-fallback').isVisible(), `${size.name}: text preview when images failed`);
    }
    await run.page.screenshot({ path: `${OUT}import-${size.name}-editor-${scenario}.png`, fullPage: true });
    check(!run.errors.length, `${size.name} ${scenario}: no page errors (${run.errors.join('; ')})`);
    await run.context.close();
  }
}

await browser.close();
console.log(failures ? `${failures} check(s) failed` : 'All import checks passed');
process.exit(failures ? 1 : 0);
