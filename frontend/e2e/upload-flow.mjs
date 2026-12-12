// Upload check (Module 4, M7): choose a video, see it refused when it's the
// wrong kind, then upload & analyse. Edge really converts the files with
// Mediabunny in the worker (WAV, and the 720p H.264 copy); the API, Supabase
// and R2 are answered here, so nothing reaches a real project or bucket.
//
//   1. backend/.venv/Scripts/python.exe frontend/e2e/make-test-videos.py
//   2. Start the app as for editor-layout.mjs (port 5199, mock hosts)
//   3. node e2e/upload-flow.mjs            (screenshots go to e2e/screenshots/)

import { mkdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/', import.meta.url));
const FIX = (name) => fileURLToPath(new URL(`./fixtures/${name}`, import.meta.url));
const USER = '11111111-1111-4111-8111-111111111111';
const SESSION = '77777777-7777-4777-8777-777777777777';
const DECK = '44444444-4444-4444-8444-444444444444';

const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
const far = Math.floor(Date.now() / 1000) + 30 * 86400;
const user = { id: USER, aud: 'authenticated', role: 'authenticated', email: 'student@example.com',
  app_metadata: {}, user_metadata: {}, created_at: '2026-11-01T00:00:00Z' };
const token = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: USER, exp: far, role: 'authenticated', aud: 'authenticated' })}.sig`;
const session = { access_token: token, refresh_token: 'mock', token_type: 'bearer', expires_in: 30 * 86400, expires_at: far, user };
const PROFILE = { id: USER, full_name: 'Sample Student', role: 'student', skill_level: 'beginner', presentation_goals: [],
  practice_reminders: false, cooldown_minutes: 0, concise_cues: false };
const DECKS = [
  { id: DECK, title: 'FYP Mid Evaluation IntelliSpeak', status: 'ready', source: 'import', slide_count: 14, est_seconds: 600,
    duration_min: 10, job_progress: 0, job_label: null, updated_at: '2026-12-05T10:00:00Z' },
  { id: '44444444-4444-4444-8444-000000000002', title: 'Social media and student mental health', status: 'ready',
    source: 'ai', slide_count: 8, est_seconds: 420, duration_min: 7, job_progress: 0, job_label: null, updated_at: '2026-12-01T10:00:00Z' },
];

const link = (name, type) => ({
  url: `https://r2.mock.test/intellispeak-recordings/${USER}/${SESSION}/${name}?X-Amz-Signature=mock`,
  method: 'PUT', headers: { 'Content-Type': type }, expires_at: new Date(Date.now() + 900_000).toISOString(),
});

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const RESETS = '2027-01-01T00:00:00Z';

async function mockBackends(context, sent, opts = {}) {
  await context.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*',
      'access-control-expose-headers': 'ETag' };
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body), headers: cors });
    if (request.method() === 'OPTIONS' && url.hostname.endsWith('mock.test')) return route.fulfill({ status: 204, headers: cors });
    if (url.hostname === 'mock.supabase.test') {
      if (url.pathname === '/auth/v1/user') return json(user);
      if (url.pathname.startsWith('/auth/v1/token')) return json(session);
      const rest = url.pathname.match(/^\/rest\/v1\/([a-z_]+)$/);
      if (rest) {
        const wantsObject = (request.headers().accept || '').includes('vnd.pgrst.object');
        const data = { profiles: [PROFILE], presentations: DECKS }[rest[1]] ?? [];
        return json(wantsObject ? data[0] ?? null : data);
      }
      return json(null);
    }
    if (url.hostname === 'api.mock.test') {
      const path = url.pathname;
      sent.order.push(`${request.method()} ${path.replace(SESSION, ':id')}`);
      if (path === '/api/analysis/usage') return json(opts.usage ?? { runner: 'modal', used: 3, limit: 120, resets_at: RESETS });
      if (request.method() === 'POST' && path === '/api/recordings' && opts.busy) {
        return json({ code: 'analysis_busy', detail: 'Analysis is paused until 1 January, when the monthly allowance resets.',
          resets_at: RESETS }, 429);
      }
      if (request.method() === 'POST' && path === '/api/recordings') {
        sent.create = request.postDataJSON();
        const ext = sent.create.compressed ? 'video.mp4' : `original.${{ 'video/quicktime': 'mov', 'video/webm': 'webm' }[sent.create.video_mime] ?? 'mp4'}`;
        return json({ session_id: SESSION, audio_upload: link('audio.wav', 'audio/wav'), video_upload: link(ext, sent.create.video_mime) }, 201);
      }
      if (path === `/api/recordings/${SESSION}/audio-complete`) return json({ analysis_status: 'queued' }, 202);
      if (path === `/api/recordings/${SESSION}/video-complete`) return json({ media_status: 'ready' });
      if (request.method() === 'DELETE' && path === `/api/recordings/${SESSION}`) {
        sent.deleted = true;
        return route.fulfill({ status: 204, headers: cors });
      }
      return json({});
    }
    if (url.hostname === 'r2.mock.test' && request.method() === 'PUT') {
      const name = url.pathname.split('/').pop();
      sent.order.push(`PUT ${name}`);
      const body = request.postDataBuffer();
      if (name === 'audio.wav' && opts.holdAudio) {
        await sleep(opts.holdAudio);
      }
      if (name !== 'audio.wav' && opts.slowVideo) await sleep(opts.slowVideo);
      sent.puts[name] = { type: request.headers()['content-type'], body, signed: url.searchParams.has('X-Amz-Signature') };
      return route.fulfill({ status: 200, headers: { ...cors, etag: '"mock"' } }).catch(() => {}); // a cancelled PUT has gone
    }
    if (url.hostname === 'localhost') return route.continue();
    return route.abort();
  });
}

// What the server's header check would find (backend parse_wav_header).
function wavFacts(buf) {
  if (!buf || buf.toString('ascii', 0, 4) !== 'RIFF' || buf.toString('ascii', 8, 12) !== 'WAVE') return null;
  let pos = 12;
  let fmt = null;
  while (pos + 8 <= buf.length) {
    const id = buf.toString('ascii', pos, pos + 4);
    const size = buf.readUInt32LE(pos + 4);
    if (id === 'fmt ') fmt = { format: buf.readUInt16LE(pos + 8), channels: buf.readUInt16LE(pos + 10), rate: buf.readUInt32LE(pos + 12), bits: buf.readUInt16LE(pos + 22) };
    if (id === 'data') return { ...fmt, seconds: (buf.length - pos - 8) / (fmt.rate * fmt.channels * (fmt.bits / 8)) };
    pos += 8 + size + (size % 2);
  }
  return null;
}

// Top-level MP4 boxes in order, and whether there's H.264 video in it.
function mp4Facts(buf) {
  const boxes = [];
  let pos = 0;
  while (pos + 8 <= buf.length) {
    let size = buf.readUInt32BE(pos);
    const type = buf.toString('ascii', pos + 4, pos + 8);
    if (size === 1) size = Number(buf.readBigUInt64BE(pos + 8));
    boxes.push(type);
    if (size < 8) break;
    pos += size;
  }
  return { boxes, avc: buf.includes(Buffer.from('avc1')) };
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

async function open(size, opts) {
  const context = await browser.newContext({
    viewport: { width: size.width, height: size.height }, isMobile: Boolean(size.mobile), hasTouch: Boolean(size.mobile),
  });
  const sent = { order: [], puts: {} };
  await mockBackends(context, sent, opts);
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

const choose = (page, name, mimeType) => page.getByTestId('upload-input').setInputFiles(
  typeof name === 'string' ? { name, mimeType, buffer: readFileSync(FIX(name)) } : name,
);
const alertText = (page) => page.locator('.alert-error').innerText();

for (const size of [{ name: '1366', width: 1366, height: 900 }, { name: '390', width: 390, height: 844, mobile: true }]) {
  const { context, page, sent, errors } = await open(size, { slowVideo: 1500 });
  if (size.mobile) {
    await page.goto(`${BASE}/upload`);
  } else {
    await page.goto(`${BASE}/dashboard`);
    await page.getByRole('link', { name: 'Upload video' }).first().click();
  }
  await page.getByText('Drop your presentation video here').waitFor();
  await page.screenshot({ path: `${OUT}upload-${size.name}-choose.png`, fullPage: true });

  // Refused files (FR4.1.2).
  await choose(page, { name: 'slides.pptx', mimeType: 'application/octet-stream', buffer: Buffer.from('PK') });
  check((await alertText(page)).includes('Choose an MP4, MOV or WebM video.'), `${size.name}: a .pptx is refused`);
  await choose(page, 'eleven-minutes.mp4', 'video/mp4');
  await page.getByText('Recordings can be up to 10 minutes').waitFor();
  check(true, `${size.name}: an 11-minute video is refused`);
  await choose(page, 'short.mp4', 'video/mp4');
  await page.getByText('Recordings need to be at least 2 minutes long').waitFor();
  check(true, `${size.name}: a 90-second video is refused`);
  await choose(page, 'silent.mp4', 'video/mp4');
  await page.getByText('This video has no sound track').waitFor();
  check(true, `${size.name}: a video with no sound is refused`);
  await choose(page, { name: 'broken.mp4', mimeType: 'video/mp4', buffer: Buffer.from('not really a video file') });
  await page.getByText('We couldn’t read this video').waitFor();
  check(true, `${size.name}: an unreadable file is refused`);

  // A good file (FR4.1.1, 4.1.3 to 4.1.7).
  await choose(page, 'talk-1080p.mp4', 'video/mp4');
  await page.getByText('2:05 ·').waitFor();
  check(await page.getByLabel('Title').inputValue() === 'talk-1080p', `${size.name}: the title comes from the file name`);
  const button = page.getByRole('button', { name: /Upload & analyze/ });
  check(await button.isDisabled(), `${size.name}: Upload & analyze waits for consent`);
  await page.getByLabel(/Reference script/).selectOption(DECK);
  await page.getByLabel('Title').fill('Mid evaluation run-through');
  await page.getByLabel(/I agree/).check();
  check(await button.isEnabled(), `${size.name}: Upload & analyze is ready with a file, title and consent`);
  await page.waitForFunction(() => document.querySelector('.recording-thumb video')?.readyState >= 2).catch(() => {});
  await page.screenshot({ path: `${OUT}upload-${size.name}-ready.png`, fullPage: true });
  const f1 = await facts(page);
  check(!f1.sideScroll && !f1.clipped.length, `${size.name}: the form fits (${JSON.stringify(f1)})`);

  const started = Date.now();
  await button.click();
  await page.locator('.stage-progress').waitFor();
  await page.getByText('Analysis has started').waitFor({ timeout: 60_000 });
  const audioSeconds = (Date.now() - started) / 1000;
  await page.screenshot({ path: `${OUT}upload-${size.name}-progress.png`, fullPage: true });
  check(!(await page.getByRole('button', { name: /Upload & analyze/ }).count()), `${size.name}: the progress bar replaces the button`);
  check(await page.getByRole('button', { name: 'Cancel' }).isVisible(), `${size.name}: Cancel stays available`);

  if (!size.mobile) {
    // Leave while the video uploads (FR4.1.8): the top bar shows it.
    await page.getByRole('link', { name: 'Open the Dashboard' }).click();
    await page.waitForURL('**/dashboard');
    const pill = page.locator('.upload-pill');
    await pill.waitFor({ timeout: 30_000 });
    check(/Compressing video|Uploading video/.test(await pill.innerText()), `${size.name}: the top bar shows the upload (${await pill.innerText()})`);
    await pill.click();
    await page.waitForURL('**/upload');
  }
  await page.getByText('Your recording is being analysed').waitFor({ timeout: 300_000 });
  const totalSeconds = (Date.now() - started) / 1000;
  await page.screenshot({ path: `${OUT}upload-${size.name}-done.png`, fullPage: true });

  const c = sent.create || {};
  check(c.title === 'Mid evaluation run-through' && c.presentation_id === DECK && c.consent === true,
    `${size.name}: create sends title, reference script and consent`);
  check(Math.abs((c.duration_s || 0) - 125) < 0.2, `${size.name}: create sends the measured length (${c.duration_s} s)`);
  const wav = wavFacts(sent.puts['audio.wav']?.body);
  check(wav && wav.format === 1 && wav.channels === 1 && wav.rate === 16000 && wav.bits === 16,
    `${size.name}: the audio is 16 kHz mono 16-bit PCM (${JSON.stringify(wav)})`);
  check(wav && Math.abs(wav.seconds - c.duration_s) < 0.05, `${size.name}: the WAV length matches what create sent`);
  check(sent.puts['audio.wav']?.type === 'audio/wav' && sent.puts['audio.wav']?.signed, `${size.name}: the audio PUT uses the signed link and type`);
  const order = sent.order.join(' > ');
  const videoName = c.compressed ? 'video.mp4' : 'original.mp4';
  check(order.indexOf('POST /api/recordings/:id/audio-complete') < order.indexOf(`PUT ${videoName}`)
    && order.indexOf('PUT audio.wav') < order.indexOf('POST /api/recordings/:id/audio-complete')
    && order.endsWith('POST /api/recordings/:id/video-complete'),
  `${size.name}: audio, then analysis, then the video (${order})`);
  if (c.compressed) {
    const mp4 = mp4Facts(sent.puts['video.mp4'].body);
    check(c.video_mime === 'video/mp4' && mp4.avc && mp4.boxes.indexOf('moov') < mp4.boxes.indexOf('mdat'),
      `${size.name}: the compressed video is H.264 MP4 with moov first (${mp4.boxes.join(',')}, ${sent.puts['video.mp4'].body.length} bytes)`);
    const dims = await page.evaluate(async (bytes) => {
      const v = document.createElement('video');
      v.src = URL.createObjectURL(new Blob([new Uint8Array(bytes)], { type: 'video/mp4' }));
      await new Promise((r, j) => { v.onloadedmetadata = r; v.onerror = j; });
      return { w: v.videoWidth, h: v.videoHeight, d: v.duration };
    }, [...sent.puts['video.mp4'].body]);
    check(dims.w === 1280 && dims.h === 720 && Math.abs(dims.d - 125) < 0.3, `${size.name}: the copy is 1280x720 and 125 s (${JSON.stringify(dims)})`);
  } else {
    console.log(`note ${size.name}: this browser can't encode H.264, so the original was uploaded`);
  }
  console.log(`time ${size.name}: audio in after ${audioSeconds.toFixed(1)} s, all done after ${totalSeconds.toFixed(1)} s`);
  const f2 = await facts(page);
  check(!f2.sideScroll && !f2.clipped.length, `${size.name}: the done state fits (${JSON.stringify(f2)})`);
  check(!errors.length, `${size.name}: no page errors (${errors.join('; ')})`);
  await context.close();
}

// MOV and WebM (FR4.1.1).
for (const [name, mime] of [['talk.mov', 'video/quicktime'], ['talk.webm', 'video/webm']]) {
  const { context, page, sent, errors } = await open({ width: 1366, height: 900 });
  await page.goto(`${BASE}/upload`);
  await choose(page, name, mime);
  await page.getByText('2:02 ·').waitFor();
  await page.getByLabel(/I agree/).check();
  await page.getByRole('button', { name: /Upload & analyze/ }).click();
  await page.getByText('Your recording is being analysed').waitFor({ timeout: 300_000 });
  const wav = wavFacts(sent.puts['audio.wav']?.body);
  check(wav && wav.rate === 16000 && wav.channels === 1 && Math.abs(wav.seconds - 122) < 0.2, `${name}: audio extracted (${wav?.seconds?.toFixed(2)} s)`);
  check(!(await page.locator('.alert-warning').count()), `${name}: the video uploaded (${sent.create?.compressed ? 'compressed' : 'original'})`);
  check(!errors.length, `${name}: no page errors (${errors.join('; ')})`);
  await context.close();
}

// The monthly allowance (spec 6.1): used up blocks the upload; a few left is a note;
// the server's own 429 names the reset day.
{
  const { context, page, sent, errors } = await open({ width: 1366, height: 900 }, { usage: { runner: 'modal', used: 120, limit: 120, resets_at: RESETS } });
  await page.goto(`${BASE}/upload`);
  const paused = page.locator('.alert-warning', { hasText: 'Analysis is paused until 1 January, when the monthly allowance resets.' });
  await paused.waitFor();
  check(true, 'allowance used up: the page says when it resets');
  await choose(page, 'talk.webm', 'video/webm');
  await page.getByText('2:02 ·').waitFor();
  await page.getByLabel(/I agree/).check();
  check(await page.getByRole('button', { name: /Upload & analyze/ }).isDisabled(), 'allowance used up: Upload & analyze is disabled');
  check(!sent.order.some((o) => o.startsWith('POST')), 'allowance used up: nothing is sent');
  check(!errors.length, `allowance used up: no page errors (${errors.join('; ')})`);
  await context.close();
}
{
  const { context, page, sent, errors } = await open({ width: 1366, height: 900 },
    { usage: { runner: 'modal', used: 115, limit: 120, resets_at: RESETS }, busy: true });
  await page.goto(`${BASE}/upload`);
  await page.locator('.alert-info', { hasText: '5 analyses left until 1 January.' }).waitFor();
  check(true, 'allowance low: a note says how many are left');
  await choose(page, 'talk.webm', 'video/webm');
  await page.getByText('2:02 ·').waitFor();
  await page.getByLabel(/I agree/).check();
  await page.getByRole('button', { name: /Upload & analyze/ }).click();
  const busy = page.locator('.alert-error', { hasText: 'Analysis is paused until 1 January, when the monthly allowance resets.' });
  await busy.waitFor({ timeout: 60_000 });
  check(true, 'server says busy: the error names the reset day');
  check(!(await page.locator('.alert-info').count()), 'server says busy: the low note gives way to the error');
  check(!sent.order.some((o) => o.includes('audio-complete')) && !sent.puts['audio.wav'], 'server says busy: nothing is uploaded');
  check(!errors.length, `server says busy: no page errors (${errors.join('; ')})`);
  await context.close();
}

// Cancel (FR4.1.9): stops the upload, deletes the session, goes back.
{
  const { context, page, sent, errors } = await open({ width: 1366, height: 900 }, { holdAudio: 4000 });
  await page.goto(`${BASE}/dashboard`);
  await page.getByRole('link', { name: 'Upload video' }).first().click();
  await choose(page, 'talk.webm', 'video/webm');
  await page.getByText('2:02 ·').waitFor();
  await page.getByLabel(/I agree/).check();
  await page.getByRole('button', { name: /Upload & analyze/ }).click();
  await page.getByText(/Uploading audio/).first().waitFor({ timeout: 60_000 });
  await page.getByRole('button', { name: 'Cancel' }).click();
  await page.waitForURL('**/dashboard');
  await sleep(500);
  check(sent.deleted === true, 'cancel: the session is deleted');
  check(!sent.order.some((o) => o.includes('audio-complete')), 'cancel: analysis never starts');
  await page.getByRole('link', { name: 'Upload video' }).first().click();
  check(await page.getByText('Drop your presentation video here').isVisible(), 'cancel: the Upload page starts fresh');
  check(!errors.length, `cancel: no page errors (${errors.join('; ')})`);
  await context.close();
}

await browser.close();
console.log(failures ? `${failures} check(s) failed` : 'All upload checks passed');
process.exit(failures ? 1 : 0);
