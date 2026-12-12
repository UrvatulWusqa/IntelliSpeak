// Live report check (Module 4, M9): one upload through the real Upload page, R2
// and the Modal dev app, watched on the report page; then every section of the
// Speech & Voice tab, playback from two observations, and Retry on a second
// session whose speech result failed. Screenshots at 1366 and 390 px.
//
//   cd frontend && node e2e/live-report.mjs ../backend/samples/6minVideo.mp4
//
// The Retry session uses the synthetic tone (e2e/fixtures/talk.webm), which
// fails with no_speech. The report offers no Retry for that reason, so the
// script relabels that test session's failure as internal_error with the
// service role, then presses the real Retry button: the API re-queues the run on
// Modal, which fails again with no_speech (the quality check, before any
// transcription).
//
// Prints ids, timings, counts and metric values only, never transcript text or
// links. Always deletes the sessions (R2 files first), checks R2 is empty under
// the user and deletes the user.

import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const OUT = fileURLToPath(new URL('./screenshots/live/', import.meta.url));
const APP = 'http://localhost:5173';
const API = 'http://localhost:8000';
const CLIP = resolve(process.argv[2] || join(ROOT, 'backend', 'samples', '6minVideo.mp4'));
const TONE = fileURLToPath(new URL('./fixtures/talk.webm', import.meta.url));
const PYTHON = join(ROOT, 'backend', '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
mkdirSync(OUT, { recursive: true });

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
if (!SUPABASE || !ANON || !SERVICE || !existsSync(CLIP) || !existsSync(TONE)) {
  console.error('Needs the repository .env (Supabase keys), the clip and e2e/fixtures/talk.webm.');
  process.exit(2);
}
const STORAGE_KEY = `sb-${new URL(SUPABASE).hostname.split('.')[0]}-auth-token`;
const admin = { apikey: SERVICE, Authorization: `Bearer ${SERVICE}`, 'Content-Type': 'application/json' };
const fetchT = (url, options = {}) => fetch(url, { ...options, signal: AbortSignal.timeout(20000) });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = (line) => console.log(`${new Date().toISOString().slice(11, 19)}  ${line}`);
let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`);
  if (!ok) failures += 1;
};

const children = [];
function start(name, command, args, options) {
  const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'], shell: options?.shell ?? false });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { out += d; });
  children.push({ name, child, log: () => out });
}
const up = async (url) => { try { return (await fetchT(url)).ok; } catch { return false; } };
async function waitFor(url, what, seconds = 60) {
  for (let i = 0; i < seconds * 2; i += 1) { if (await up(url)) return; await sleep(500); }
  throw new Error(`${what} did not start at ${url}`);
}
function stopServers() {
  for (const { child } of children) {
    if (child.exitCode !== null) continue;
    if (process.platform === 'win32') spawnSync('taskkill', ['/pid', String(child.pid), '/T', '/F'], { stdio: 'ignore' });
    else child.kill('SIGTERM');
  }
}

const R2_LIST = `
import json, sys
import boto3
from botocore.config import Config
from app.core.config import get_settings
s = get_settings()
c = boto3.client("s3", endpoint_url=s.r2_endpoint, aws_access_key_id=s.r2_access_key_id,
                 aws_secret_access_key=s.r2_secret_access_key, region_name="auto", config=Config(signature_version="s3v4"))
print(json.dumps([o["Key"] for o in c.list_objects_v2(Bucket=s.r2_bucket, Prefix=sys.argv[1]).get("Contents", [])]))
`;
function r2List(prefix) {
  const res = spawnSync(PYTHON, ['-c', R2_LIST, prefix], { cwd: join(ROOT, 'backend'), encoding: 'utf8' });
  if (res.status !== 0) throw new Error('R2 listing failed');
  return JSON.parse(res.stdout.trim().split('\n').pop());
}

async function rest(path, options = {}) {
  const res = await fetchT(`${SUPABASE}/rest/v1/${path}`, { headers: admin, ...options });
  if (!res.ok) throw new Error(`${options.method || 'GET'} ${path.split('?')[0]} failed (${res.status})`);
  return res.status === 204 ? null : res.json();
}

async function createUser() {
  const email = `e2e-${randomBytes(6).toString('hex')}@example.com`;
  const password = `E2e-${randomBytes(12).toString('base64url')}9!`;
  const res = await fetchT(`${SUPABASE}/auth/v1/admin/users`, {
    method: 'POST', headers: admin,
    body: JSON.stringify({ email, password, email_confirm: true, user_metadata: { full_name: 'E2E Report User' } }),
  });
  if (!res.ok) throw new Error(`could not create the test user (${res.status})`);
  const user = await res.json();
  const login = await fetchT(`${SUPABASE}/auth/v1/token?grant_type=password`, {
    method: 'POST', headers: { apikey: ANON, 'Content-Type': 'application/json' }, body: JSON.stringify({ email, password }),
  });
  if (!login.ok) throw new Error(`could not sign the test user in (${login.status})`);
  return { id: user.id, session: await login.json() };
}

let testUser = null;
let browser = null;
let cleaning = null;
function cleanUp() {
  cleaning ??= (async () => {
    if (browser) await browser.close().catch(() => {});
    if (testUser) {
      try {
        const sessions = await rest(`sessions?user_id=eq.${testUser.id}&select=id`);
        for (const { id } of sessions) {
          const del = await fetchT(`${API}/api/recordings/${id}`, {
            method: 'DELETE', headers: { Authorization: `Bearer ${testUser.session.access_token}` },
          });
          check(del.status === 204, `cleanup: DELETE /api/recordings/${id.slice(0, 8)}… answered ${del.status}`);
        }
        const left = await rest(`sessions?user_id=eq.${testUser.id}&select=id`);
        const runs = await rest(`analysis_module_runs?user_id=eq.${testUser.id}&select=id`);
        const results = await rest(`analysis_results?user_id=eq.${testUser.id}&select=id`);
        const tr = await rest(`transcripts?user_id=eq.${testUser.id}&select=session_id`);
        check(!left.length && !runs.length && !results.length && !tr.length, 'cleanup: sessions, runs, results and transcripts are gone');
        const objects = r2List(`${testUser.id}/`);
        check(objects.length === 0, `cleanup: nothing left in R2 under the user (${objects.length})`);
      } catch (e) {
        check(false, `cleanup failed: ${e.message}`);
      }
      const res = await fetchT(`${SUPABASE}/auth/v1/admin/users/${testUser.id}`, { method: 'DELETE', headers: admin });
      const gone = await fetchT(`${SUPABASE}/auth/v1/admin/users/${testUser.id}`, { headers: admin });
      check(res.ok && gone.status === 404, 'cleanup: the test user is deleted');
    }
    stopServers();
  })();
  return cleaning;
}
for (const signal of ['SIGINT', 'SIGTERM', 'SIGBREAK']) {
  process.on(signal, async () => { log(`${signal}: cleaning up…`); await cleanUp(); process.exit(130); });
}

async function upload(page, file) {
  await page.goto(`${APP}/upload`);
  await page.getByText('Drop your presentation video here').waitFor({ timeout: 60_000 });
  await page.getByTestId('upload-input').setInputFiles(file);
  await page.locator('.recording-file .import-ok').waitFor({ timeout: 60_000 });
  await page.getByLabel(/I agree/).check();
  await page.getByRole('button', { name: /Upload & analyze/ }).click();
  await page.getByText('Analysis has started').waitFor({ timeout: 180_000 });
  const [s] = await rest(`sessions?user_id=eq.${testUser.id}&select=id&order=created_at.desc&limit=1`);
  return s.id;
}

// Labels the report page shows while it waits, read from the page itself.
async function watchProgress(page, sessionId, timeoutMs) {
  const seen = [];
  const end = Date.now() + timeoutMs;
  while (Date.now() < end) {
    const label = await page.locator('.report-processing .stage-label').textContent({ timeout: 1000 }).catch(() => null);
    const value = await page.getByRole('progressbar', { name: 'Analysis progress' }).getAttribute('aria-valuenow', { timeout: 1000 }).catch(() => null);
    if (label && `${value}% ${label}` !== seen.at(-1)) {
      seen.push(`${value}% ${label}`);
      log(`   page: ${value}% · ${label}`);
    }
    if (await page.locator('.report-tabs').count()) return seen;
    await sleep(500);
  }
  throw new Error(`report ${sessionId.slice(0, 8)}… did not finish in time`);
}

const facts = (page) => page.evaluate(() => {
  const vw = document.documentElement.clientWidth;
  const clipped = [...document.querySelectorAll('.page *')]
    .filter((el) => el.getClientRects().length && !el.closest('.sr-only') && !el.closest('.report-tabs'))
    .filter((el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.right > vw + 1; })
    .map((el) => `${el.tagName.toLowerCase()}.${[...el.classList].join('.')}`);
  return { sideScroll: document.documentElement.scrollWidth > vw, clipped: clipped.slice(0, 5) };
});

try {
  if (!(await up(`${API}/api/health`))) {
    log('starting the backend on port 8000');
    start('backend', PYTHON, ['-m', 'uvicorn', 'app.main:app', '--port', '8000'], { cwd: join(ROOT, 'backend') });
    await waitFor(`${API}/api/health`, 'The backend');
  } else log('using the backend already on port 8000');
  if (!(await up(APP))) {
    log('starting the app on port 5173');
    start('app', 'npx', ['vite', '--port', '5173', '--strictPort'], { cwd: join(ROOT, 'frontend'), shell: true });
    await waitFor(APP, 'The app', 90);
  } else log('using the app already on port 5173');

  testUser = await createUser();
  log(`test user ${testUser.id}`);
  log(`modal window starts ${new Date().toISOString()}`);
  browser = await chromium.launch({ channel: 'msedge' });
  const newContext = async (width, height, mobile = false) => {
    const context = await browser.newContext({ viewport: { width, height }, isMobile: mobile, hasTouch: mobile });
    await context.addInitScript(([key, value]) => {
      localStorage.setItem('intellispeak.rememberMe', '1');
      localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 86400000));
      localStorage.setItem(key, value);
    }, [STORAGE_KEY, JSON.stringify(testUser.session)]);
    return context;
  };
  const context = await newContext(1366, 900);
  const uploadPage = await context.newPage();
  const errors = [];
  uploadPage.on('pageerror', (e) => errors.push(`upload: ${e.message}`));

  // 1. Upload; watch the report in a second tab while the video finishes.
  const started = Date.now();
  const sid = await upload(uploadPage, CLIP);
  log(`session ${sid}: audio in after ${((Date.now() - started) / 1000).toFixed(1)} s`);
  const report = await context.newPage();
  report.on('pageerror', (e) => errors.push(`report: ${e.message}`));
  await report.goto(`${APP}/reports/${sid}`);
  await report.locator('.report-processing').waitFor({ timeout: 30_000 });
  await report.screenshot({ path: `${OUT}report-processing-1366.png` });
  const videoDone = uploadPage.getByText('Your recording is being analysed').waitFor({ timeout: 600_000 })
    .then(() => log(`video in after ${((Date.now() - started) / 1000).toFixed(1)} s`));
  const seen = await watchProgress(report, sid, 900_000);
  await videoDone;
  check(seen.length >= 3, `the report page showed live progress (${seen.length} steps)`);
  log(`report ready after ${((Date.now() - started) / 1000).toFixed(0)} s`);

  // 2. Every section, against the saved result.
  await report.getByRole('heading', { name: 'Key metrics' }).waitFor({ timeout: 30_000 });
  const [row] = await rest(`analysis_results?session_id=eq.${sid}&module=eq.speech&select=status,score,metrics`);
  const r = row.metrics;
  const [run] = await rest(`analysis_module_runs?session_id=eq.${sid}&select=status,runner,attempts,metrics_ms`);
  log(`run: ${run.status} on ${run.runner}, attempts ${run.attempts}, ms ${JSON.stringify(run.metrics_ms)}`);
  const header = await report.locator('.report-header').innerText();
  check(header.includes('Complete') && header.includes('Speech only') && header.includes(String(r.score)), `header: Complete, Speech only ${r.score}`);
  check(/Uploaded recording · .+ · \d+ min( \d+ sec)?/.test(header), 'header: type, date and duration');
  check((await report.locator('.score-ring').getAttribute('aria-label')).includes(String(r.score)), 'summary: score ring');
  check((await report.locator('.speech-summary .muted').innerText()).length > 20, 'summary: sentences shown');
  const cards = await report.locator('.metric-card').allInnerTexts();
  const dashes = cards.filter((c) => c.includes('Not measured'));
  check(cards.length === 5 && !dashes.length, `metrics: five cards with values (${cards.map((c) => c.split('\n').slice(0, 2).join(' ')).join(' | ')})`);
  const obs = r.observations || [];
  check(await report.locator('.observation-list li').count() === obs.length && obs.length > 0, `observations: ${obs.length} shown`);
  check(await report.locator('.pace-bar').count() === (r.pace_segments || []).length && await report.locator('.pace-bar.fastest').count() === (r.pace_fastest_segment == null ? 0 : 1),
    `pace chart: ${(r.pace_segments || []).length} bars, fastest ${r.pace_fastest_segment}`);
  check(await report.locator('.recommendation-list li').count() === (r.recommendations || []).length, `recommendations: ${(r.recommendations || []).length} shown`);
  const practise = await report.locator('.recommendation-practise').allInnerTexts();
  check(practise.every((p) => p.includes('·') || /1 exercise/.test(p)), `recommendations: exercise titles found (${practise.length} links)`);
  const quality = r.quality || {};
  check((await report.locator('.alert-warning').count()) === (quality.warnings?.length || quality.confidence === 'low' ? 1 : 0),
    `quality banner matches (${quality.confidence}, warnings ${JSON.stringify(quality.warnings)})`);
  let f = await facts(report);
  check(!f.sideScroll && !f.clipped.length, `1366: no sideways scroll or clipping ${f.clipped.join(' ')}`);
  await report.screenshot({ path: `${OUT}report-1366.png`, fullPage: true });

  // 3. Play two observations: each should start 2 s before its moment.
  const buttons = report.locator('.observation-play');
  for (const i of [0, Math.min(1, obs.length - 1)].filter((v, k, a) => a.indexOf(v) === k)) {
    const target = Math.max(0, obs[i].t - 2);
    await buttons.nth(i).click();
    const at = await report.waitForFunction((want) => {
      const v = document.querySelector('.recording-player video, .recording-player audio');
      if (!v || v.readyState < 1 || v.seeking) return false;
      return Math.abs(v.currentTime - want) < 1.5 ? v.currentTime : false;
    }, target, { timeout: 20_000 }).then((h) => h.jsonValue()).catch(() => null);
    const kind = await report.locator('.recording-player video').count() ? 'video' : 'audio';
    check(at != null, `playback ${i + 1}: observation at ${obs[i].t.toFixed(1)} s opened the ${kind} at ${at?.toFixed(2)} s (want ${target.toFixed(1)})`);
    if (i === 0) await report.screenshot({ path: `${OUT}report-playback-1366.png` });
  }
  const playing = await report.evaluate(() => !document.querySelector('.recording-player video, .recording-player audio')?.paused);
  check(playing, 'playback: it plays after the seek');

  // 4. The same report on a phone.
  const phone = await newContext(390, 844, true);
  const mobile = await phone.newPage();
  mobile.on('pageerror', (e) => errors.push(`390: ${e.message}`));
  await mobile.goto(`${APP}/reports/${sid}`);
  await mobile.getByRole('heading', { name: 'Key metrics' }).waitFor({ timeout: 30_000 });
  f = await facts(mobile);
  check(!f.sideScroll && !f.clipped.length, `390: no sideways scroll or clipping ${f.clipped.join(' ')}`);
  await mobile.screenshot({ path: `${OUT}report-390.png`, fullPage: true });
  await mobile.getByRole('tab', { name: 'Overview' }).click();
  await mobile.screenshot({ path: `${OUT}report-overview-390.png`, fullPage: true });
  await phone.close();

  // 5. Retry on a second session whose speech result failed.
  const sid2 = await upload(uploadPage, TONE);
  log(`retry session ${sid2}`);
  await uploadPage.getByText('Your recording is being analysed').waitFor({ timeout: 300_000 });
  await report.goto(`${APP}/reports/${sid2}`);
  await watchProgress(report, sid2, 600_000);
  await report.getByRole('heading', { name: 'Speech results aren’t available' }).waitFor({ timeout: 30_000 });
  check((await report.locator('.report-unavailable').innerText()).includes('enough speech'), 'no speech: the reason is shown');
  check(await report.getByRole('button', { name: 'Retry analysis' }).count() === 0, 'no speech: no Retry (a retry cannot change it)');
  await report.screenshot({ path: `${OUT}report-no-speech-1366.png`, fullPage: true });

  const [failedRun] = await rest(`analysis_module_runs?session_id=eq.${sid2}&select=id,status,error_code,claimed_at`);
  const [failedRow] = await rest(`analysis_results?session_id=eq.${sid2}&module=eq.speech&select=metrics`);
  await rest(`analysis_module_runs?id=eq.${failedRun.id}`, { method: 'PATCH', body: JSON.stringify({ error_code: 'internal_error' }) });
  await rest(`analysis_results?session_id=eq.${sid2}&module=eq.speech`, {
    method: 'PATCH', body: JSON.stringify({ error_message: 'internal_error', metrics: { ...failedRow.metrics, unavailable_reason: 'internal_error' } }),
  });
  log('relabelled the test session\'s failure as internal_error (service role)');
  await report.reload();
  const retry = report.getByRole('button', { name: 'Retry analysis' });
  await retry.waitFor({ timeout: 30_000 });
  check((await report.locator('.report-unavailable').innerText()).includes('audio is still stored'), 'retryable: says the audio is stored');
  await report.screenshot({ path: `${OUT}report-retry-1366.png`, fullPage: true });
  await retry.click();
  await report.locator('.report-processing').waitFor({ timeout: 30_000 });
  check(true, 'Retry: the page went back to progress');
  const retrySeen = await watchProgress(report, sid2, 600_000);
  log(`retry progress steps: ${retrySeen.length}`);
  const [again] = await rest(`analysis_module_runs?session_id=eq.${sid2}&select=status,error_code,attempts,claimed_at,runner`);
  check(again.claimed_at !== failedRun.claimed_at && again.runner === 'modal', 'Retry: the run was claimed again on Modal');
  check(again.status === 'failed' && again.error_code === 'no_speech' && again.attempts === 1,
    `Retry: it failed again with no_speech, attempts reset (${again.status}, ${again.error_code}, ${again.attempts})`);
  await report.getByRole('heading', { name: 'Speech results aren’t available' }).waitFor({ timeout: 30_000 });
  check((await report.locator('.report-unavailable').innerText()).includes('enough speech'), 'Retry: the page shows the new outcome');
  const notes = await rest(`notifications?user_id=eq.${testUser.id}&select=kind`);
  log(`notifications: ${notes.map((n) => n.kind).join(', ')}`);
  check(!errors.length, `no page errors (${errors.join('; ')})`);
  log(`modal window ends ${new Date().toISOString()}`);
} catch (e) {
  check(false, e.message);
  for (const { name, log: out } of children) {
    const tail = out().split('\n').filter((l) => !/key|token|secret|X-Amz/i.test(l)).slice(-15).join('\n');
    if (tail) console.log(`--- ${name} (last lines) ---\n${tail}`);
  }
} finally {
  await cleanUp();
}
console.log(failures ? `${failures} check(s) failed` : 'All live report checks passed');
process.exit(failures ? 1 : 0);
