// Live end-to-end run against the real Supabase project (spec 10.1, phase 8).
// Run it once the Module 2 migrations are applied:
//
//   cd frontend && node e2e/live-run.mjs
//   cd frontend && node e2e/live-run.mjs --servers-only   (starts and stops the servers; no Supabase calls)
//
// What it does:
//   1. Starts its own backend on port 8010 with GEMINI_FAKE=1 and no Gemini key,
//      so AI replies come from the recorded fixtures and no AI quota is spent,
//      and its own app on port 5198 pointed at that backend.
//   2. Creates a temporary, already-confirmed test user (e2e-<random>@example.com)
//      with the service role key, and signs it in with the anon key.
//   3. Runs the same steps as full-flow.mjs in Edge: brief, outline edit, script,
//      editor, chat, export, import with speaker notes, exercises.
//   4. Always cleans up: deletes the user's files from both storage buckets, then
//      the user (its profile, presentations, slides, usage rows and exercises go
//      with it), checks the user is gone, and stops both servers.
//
// Keys are read from the repository's .env. The service role key stays in this
// Node process: it is never given to Vite or the browser.

import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { mkdirSync, readFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import * as steps from './flow-steps.mjs';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const OUT = fileURLToPath(new URL('./screenshots/live/', import.meta.url));
const API_PORT = 8010;
const APP_PORT = 5198;
const API = `http://localhost:${API_PORT}`;
const APP = `http://localhost:${APP_PORT}`;
mkdirSync(OUT, { recursive: true });

// -- Settings ------------------------------------------------------------------------

function readEnv(path) {
  const env = {};
  for (const line of readFileSync(path, 'utf8').split(/\r?\n/)) {
    const m = line.match(/^\s*([A-Z0-9_]+)\s*=\s*(.*?)\s*$/);
    if (m) env[m[1]] = m[2].replace(/^(['"])(.*)\1$/, '$2');
  }
  return env;
}
const env = readEnv(join(ROOT, '.env'));
const SUPABASE = (env.SUPABASE_URL || '').replace(/\/$/, '');
const ANON = env.SUPABASE_ANON_KEY || env.VITE_SUPABASE_ANON_KEY;
const SERVICE = env.SUPABASE_SERVICE_ROLE_KEY;
if (!SUPABASE || !ANON || !SERVICE) {
  console.error('SUPABASE_URL, SUPABASE_ANON_KEY and SUPABASE_SERVICE_ROLE_KEY must be set in the repository .env.');
  process.exit(2);
}
const STORAGE_KEY = `sb-${new URL(SUPABASE).hostname.split('.')[0]}-auth-token`;
const admin = { apikey: SERVICE, Authorization: `Bearer ${SERVICE}`, 'Content-Type': 'application/json' };

// Every network call gives up after 20 seconds, so no request can hang the run.
const fetchT = (url, options = {}) => fetch(url, { ...options, signal: AbortSignal.timeout(20000) });

let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`);
  if (!ok) failures += 1;
};

// -- Servers ---------------------------------------------------------------------------

const children = [];
function start(name, command, args, options) {
  const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'] });
  let log = '';
  child.stdout.on('data', (d) => { log += d; });
  child.stderr.on('data', (d) => { log += d; });
  children.push({ name, child, log: () => log });
  return child;
}

async function waitFor(url, what, seconds = 60) {
  for (let i = 0; i < seconds * 2; i += 1) {
    try {
      const res = await fetchT(url);
      if (res.ok) return;
    } catch { /* not up yet */ }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`${what} did not start at ${url}`);
}

function stopServers() {
  for (const { child } of children) {
    if (child.exitCode !== null) continue;
    if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' });
    else child.kill('SIGTERM');
  }
}

// -- The test user ---------------------------------------------------------------------

async function createUser() {
  const email = `e2e-${randomBytes(6).toString('hex')}@example.com`;
  const password = `E2e-${randomBytes(12).toString('base64url')}9!`;
  const res = await fetchT(`${SUPABASE}/auth/v1/admin/users`, {
    method: 'POST', headers: admin,
    body: JSON.stringify({ email, password, email_confirm: true, user_metadata: { full_name: 'E2E Test User' } }),
  });
  if (!res.ok) throw new Error(`could not create the test user (${res.status})`);
  const user = await res.json();
  const login = await fetchT(`${SUPABASE}/auth/v1/token?grant_type=password`, {
    method: 'POST', headers: { apikey: ANON, 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password }),
  });
  if (!login.ok) throw new Error(`could not sign the test user in (${login.status})`);
  return { id: user.id, session: await login.json() };
}

async function listFiles(bucket, prefix) {
  const res = await fetchT(`${SUPABASE}/storage/v1/object/list/${bucket}`, {
    method: 'POST', headers: admin, body: JSON.stringify({ prefix, limit: 1000 }),
  });
  if (!res.ok) return [];
  const paths = [];
  for (const item of await res.json()) {
    const path = `${prefix}${item.name}`;
    if (item.id) paths.push(path);
    else paths.push(...await listFiles(bucket, `${path}/`)); // a folder
  }
  return paths;
}

async function deleteUser(userId) {
  let removed = 0;
  for (const bucket of ['presentation-uploads', 'slide-images']) {
    const paths = await listFiles(bucket, `${userId}/`);
    if (!paths.length) continue;
    const res = await fetchT(`${SUPABASE}/storage/v1/object/${bucket}`, { method: 'DELETE', headers: admin, body: JSON.stringify({ prefixes: paths }) });
    if (res.ok) removed += paths.length;
  }
  const res = await fetchT(`${SUPABASE}/auth/v1/admin/users/${userId}`, { method: 'DELETE', headers: admin });
  const gone = await fetchT(`${SUPABASE}/auth/v1/admin/users/${userId}`, { headers: admin });
  const left = (await listFiles('presentation-uploads', `${userId}/`)).length + (await listFiles('slide-images', `${userId}/`)).length;
  check(res.ok && gone.status === 404 && left === 0, `cleanup: ${removed} files and the test user deleted`);
}

// Waits until background slide images are finished, so none arrive after cleanup.
async function waitForRenders(session) {
  const headers = { apikey: ANON, Authorization: `Bearer ${session.access_token}` };
  for (let i = 0; i < 90; i += 1) {
    const res = await fetchT(`${SUPABASE}/rest/v1/presentations?select=render_status,status`, { headers });
    const rows = res.ok ? await res.json() : [];
    if (!rows.some((r) => ['pending', 'rendering'].includes(r.render_status) || r.status === 'generating')) return;
    await new Promise((r) => setTimeout(r, 2000));
  }
}

// -- A small deck with speaker notes, made with python-pptx ------------------------------

function sampleDeck() {
  const path = join(tmpdir(), `intellispeak-e2e-${randomBytes(4).toString('hex')}.pptx`);
  const code = [
    'import sys',
    'from pptx import Presentation',
    'p = Presentation()',
    'slides = [("Sleep and screens", "A talk for first-year students", "Welcome everyone. Today is about sleep and screens."),',
    '          ("What we found", "Later scrolling, later sleep", "Two findings stand out from the studies we read."),',
    '          ("One change", "Phone outside the bedroom", "")]',
    'for title, body, notes in slides:',
    '    s = p.slides.add_slide(p.slide_layouts[1])',
    '    s.shapes.title.text = title',
    '    s.placeholders[1].text = body',
    '    if notes:',
    '        s.notes_slide.notes_text_frame.text = notes',
    'p.save(sys.argv[1])',
  ].join('\n');
  const python = join(ROOT, 'backend', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  const out = spawnSync(python, ['-c', code, path], { encoding: 'utf8' });
  if (out.status !== 0) throw new Error(`could not make the sample deck: ${out.stderr}`);
  return path;
}

// -- Run ----------------------------------------------------------------------------------

const log = (line) => console.log(`${new Date().toISOString().slice(11, 19)}  ${line}`);

// Runs one step with a time limit. While it runs, prints what the page shows every
// 10 seconds, so a slow step is visible instead of looking hung.
async function step(name, seconds, fn, page = null) {
  log(`-> ${name} (limit ${seconds} s)`);
  const started = Date.now();
  const beat = setInterval(async () => {
    const where = page ? await page.evaluate(() => {
      const busy = document.querySelector('.job-progress, .import-working, [aria-busy="true"], [role="status"]');
      return `${location.pathname}${busy ? ` · ${busy.textContent.trim().slice(0, 70)}` : ''}`;
    }).catch(() => 'page busy') : '';
    log(`   … ${name}: ${Math.round((Date.now() - started) / 1000)} s${where ? ` · ${where}` : ''}`);
  }, 10000);
  let timer;
  try {
    return await Promise.race([
      fn(),
      new Promise((_, reject) => {
        timer = setTimeout(() => reject(new Error(`${name} timed out after ${seconds} s`)), seconds * 1000);
      }),
    ]);
  } finally {
    clearInterval(beat);
    clearTimeout(timer);
    log(`   ${name}: ${Math.round((Date.now() - started) / 1000)} s`);
  }
}

let testUser = null;
let browser = null;
let cleaning = null;

// Runs once, whether the run ends normally, fails, or is stopped with Ctrl+C.
function cleanUp() {
  cleaning ??= (async () => {
    if (browser) await browser.close().catch(() => {});
    if (testUser) {
      await step('clean-up: delete the test user and its files', 60, () => deleteUser(testUser.id))
        .catch((e) => check(false, `cleanup failed: ${e.message}. Delete the e2e-… user in Supabase > Authentication.`));
    }
    stopServers();
  })();
  return cleaning;
}

for (const signal of ['SIGINT', 'SIGTERM', 'SIGBREAK']) {
  process.on(signal, async () => {
    log(`${signal}: stopping and cleaning up…`);
    await cleanUp();
    process.exit(130);
  });
}

try {
  const python = join(ROOT, 'backend', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
  start('backend', python, ['-m', 'uvicorn', 'app.main:app', '--port', String(API_PORT)], {
    cwd: join(ROOT, 'backend'),
    env: { ...process.env, GEMINI_FAKE: '1', GEMINI_API_KEY: '', CORS_ORIGINS: APP },
  });
  // The app gets only what Vite already reads from .env (VITE_ variables), plus the API address.
  const appEnv = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/SERVICE_ROLE|GEMINI|SECRET/i.test(k)));
  start('app', process.execPath, [join(ROOT, 'frontend', 'node_modules', 'vite', 'bin', 'vite.js'), '--port', String(APP_PORT), '--strictPort'], {
    cwd: join(ROOT, 'frontend'), env: { ...appEnv, VITE_API_BASE_URL: API },
  });
  await step('start the backend', 90, () => waitFor(`${API}/api/health`, 'The backend', 85));
  await step('start the app', 90, () => waitFor(APP, 'The app', 85));
  check(true, `servers: backend on ${API_PORT} (GEMINI_FAKE=1), app on ${APP_PORT}`);
  if (process.argv.includes('--servers-only')) throw Object.assign(new Error('servers only'), { done: true });

  testUser = await step('create the test user', 30, createUser);
  check(true, 'user: temporary test user created and signed in');
  const deckPath = await step('make the sample deck', 60, async () => sampleDeck());

  browser = await step('open Edge', 60, () => chromium.launch({ channel: 'msedge' }));
  const context = await browser.newContext({ viewport: { width: 1366, height: 900 }, acceptDownloads: true });
  await context.addInitScript(([key, value]) => {
    localStorage.setItem('intellispeak.rememberMe', '1');
    localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 86400000));
    localStorage.setItem(key, value);
    sessionStorage.setItem('intellispeak.refineOpen', '0');
  }, [STORAGE_KEY, JSON.stringify(testUser.session)]);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  // Failed API and Supabase requests are printed as they happen, to show why a step stalls.
  page.on('response', (r) => {
    const url = r.url();
    if (r.status() >= 400 && (url.startsWith(API) || url.startsWith(SUPABASE))) {
      log(`   ! ${r.request().method()} ${url.replace(SUPABASE, '<supabase>').replace(API, '<api>').split('?')[0]} -> ${r.status()}`);
    }
  });
  page.on('requestfailed', (r) => {
    // ERR_ABORTED is a request cut short by moving to another page: not a failure.
    if (r.failure()?.errorText === 'net::ERR_ABORTED') return;
    if (r.url().startsWith(API) || r.url().startsWith(SUPABASE)) log(`   ! request failed: ${r.url().split('?')[0]} (${r.failure()?.errorText})`);
  });
  const ctx = { page, base: APP, check, live: true, shot: (name) => page.screenshot({ path: `${OUT}${name}.png`, fullPage: true }) };

  try {
    // --steps=presentation,import,exercises runs only those parts (all by default).
    const only = process.argv.find((a) => a.startsWith('--steps='))?.slice(8).split(',');
    const wanted = (part) => !only || only.includes(part);
    if (wanted('presentation')) {
      const id = await step('brief to outline', 90, () => steps.briefToOutline(ctx), page);
      await step('edit the outline', 45, () => steps.editOutline(ctx), page);
      await step('write the script', 180, () => steps.writeScript(ctx, id), page);
      await step('AI chat', 90, () => steps.refine(ctx), page);
      await step('export', 90, () => steps.exportDeck(ctx, OUT), page);
    }
    if (wanted('import')) await step('import with speaker notes', 150, () => steps.importWithNotes(ctx, deckPath), page);
    if (wanted('exercises')) await step('exercises', 90, () => steps.exercises(ctx), page);
  } catch (err) {
    check(false, `stopped: ${err.message.split('\n')[0]}`);
    await page.screenshot({ path: `${OUT}live-stopped.png`, fullPage: true }).catch(() => {});
    log(`   screenshot: ${OUT}live-stopped.png`);
  }
  check(!errors.length, `no page errors (${errors.join('; ')})`);
  await step('wait for slide images to finish', 200, () => waitForRenders(testUser.session));
} catch (err) {
  if (!err.done) {
    check(false, err.message);
    for (const { name, log: output } of children) console.log(`--- ${name} log (last lines) ---\n${output().split('\n').slice(-15).join('\n')}`);
  }
} finally {
  await cleanUp();
}

console.log(failures ? `${failures} check(s) failed` : 'All live checks passed');
process.exit(failures ? 1 : 0);
