// Live upload check (Module 4): the Upload page against the real Supabase
// project, R2 bucket and the deployed Modal app (dev environment).
//
//   cd frontend && node e2e/live-upload.mjs ../backend/samples/real-test.mp4
//   cd frontend && node e2e/live-upload.mjs e2e/fixtures/talk.webm --expect no_speech
//
// The second form checks the "speech unavailable" path with a clip that has
// sound but no speech (the synthetic tone): the quality check stops the run
// before transcription, the session fails with a notification, and the result
// row says why.
//
// Use a clip just over the 2-minute minimum (uploads under 2 minutes are refused): one speech run on Modal's T4 costs a few cents
// of the monthly credit. What it does:
//   1. Uses the app on http://localhost:5173 (the only origin the bucket's CORS
//      allows), starting it if it isn't running, and the backend on
//      http://localhost:8000 (what the app calls), starting it if needed. The
//      backend uses the .env settings: ANALYSIS_RUNNER (modal) and MODAL_ENVIRONMENT.
//   2. Creates a temporary, already-confirmed test user with the service role key.
//   3. In Edge: chooses the clip, ticks consent, Upload & analyze, waits until the
//      video is in.
//   4. Checks R2 holds audio.wav and the video with the sizes the backend recorded,
//      the speech run finished on Modal, the transcript is saved and the session
//      finished, with its notification.
//   5. Always cleans up: DELETE /api/recordings/{id} (R2 files, then the session),
//      checks nothing is left in R2 under the user, deletes the user, and stops
//      only the servers it started.
//
// Prints ids, sizes, timings and counts only, never transcript text or links.
// The service role and R2 keys stay in this process and the Python helper.

import { spawn, spawnSync } from 'node:child_process';
import { randomBytes } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync } from 'node:fs';
import { basename, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';

const ROOT = fileURLToPath(new URL('../../', import.meta.url));
const OUT = fileURLToPath(new URL('./screenshots/live/', import.meta.url));
const APP = 'http://localhost:5173';
const API = 'http://localhost:8000';
const args = process.argv.slice(2);
const expectAt = args.indexOf('--expect');
const EXPECT = expectAt >= 0 ? args.splice(expectAt, 2)[1] : null; // null (a full report) or no_speech
const CLIP = resolve(args[0] || join(ROOT, 'backend', 'samples', 'real-test.mp4'));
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
if (!SUPABASE || !ANON || !SERVICE || !env.R2_ACCESS_KEY_ID) {
  console.error('SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY and the R2_* keys must be set in the repository .env.');
  process.exit(2);
}
if (!existsSync(CLIP)) {
  console.error(`No clip at ${CLIP}`);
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

// -- Servers (only the ones this script starts are stopped) ---------------------------

const children = [];
function start(name, command, args, options) {
  const child = spawn(command, args, { ...options, stdio: ['ignore', 'pipe', 'pipe'], shell: options?.shell ?? false });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { out += d; });
  children.push({ name, child, log: () => out });
}
const up = async (url) => {
  try {
    return (await fetchT(url)).ok;
  } catch {
    return false;
  }
};
async function waitFor(url, what, seconds = 60) {
  for (let i = 0; i < seconds * 2; i += 1) {
    if (await up(url)) return;
    await sleep(500);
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

// -- R2, through the backend's own settings (keys never leave Python) -----------------

const R2_LIST = `
import json, sys
import boto3
from botocore.config import Config
from app.core.config import get_settings
s = get_settings()
c = boto3.client("s3", endpoint_url=s.r2_endpoint, aws_access_key_id=s.r2_access_key_id,
                 aws_secret_access_key=s.r2_secret_access_key, region_name="auto",
                 config=Config(signature_version="s3v4"))
prefix = sys.argv[1]
out = []
for o in c.list_objects_v2(Bucket=s.r2_bucket, Prefix=prefix).get("Contents", []):
    h = c.head_object(Bucket=s.r2_bucket, Key=o["Key"])
    out.append({"name": o["Key"][len(prefix):], "size": o["Size"], "type": h.get("ContentType")})
print(json.dumps(out))
`;
function r2List(prefix) {
  const res = spawnSync(PYTHON, ['-c', R2_LIST, prefix], { cwd: join(ROOT, 'backend'), encoding: 'utf8' });
  if (res.status !== 0) throw new Error(`R2 listing failed: ${res.stderr.split('\n').filter(Boolean).pop()}`);
  return JSON.parse(res.stdout.trim().split('\n').pop());
}

// -- Supabase -----------------------------------------------------------------------------

async function rest(path) {
  const res = await fetchT(`${SUPABASE}/rest/v1/${path}`, { headers: admin });
  if (!res.ok) throw new Error(`GET ${path.split('?')[0]} failed (${res.status})`);
  return res.json();
}

async function createUser() {
  const email = `e2e-${randomBytes(6).toString('hex')}@example.com`;
  const password = `E2e-${randomBytes(12).toString('base64url')}9!`;
  const res = await fetchT(`${SUPABASE}/auth/v1/admin/users`, {
    method: 'POST', headers: admin,
    body: JSON.stringify({ email, password, email_confirm: true, user_metadata: { full_name: 'E2E Upload User' } }),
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
let sessionId = null;
let browser = null;
let cleaning = null;

function cleanUp() {
  cleaning ??= (async () => {
    if (browser) await browser.close().catch(() => {});
    if (testUser) {
      try {
        if (!sessionId) sessionId = (await rest(`sessions?user_id=eq.${testUser.id}&select=id`))[0]?.id ?? null;
        if (sessionId) {
          const resRows = await rest(`analysis_results?session_id=eq.${sessionId}&select=id`);
          if (resRows.length) log(`   ${resRows.length} result row(s) to go with the session`);
          const del = await fetchT(`${API}/api/recordings/${sessionId}`, {
            method: 'DELETE', headers: { Authorization: `Bearer ${testUser.session.access_token}` },
          });
          check(del.status === 204, `cleanup: DELETE /api/recordings/{id} answered ${del.status}`);
          const rows = await rest(`sessions?id=eq.${sessionId}&select=id`);
          const runs = await rest(`analysis_module_runs?session_id=eq.${sessionId}&select=id`);
          const tr = await rest(`transcripts?session_id=eq.${sessionId}&select=session_id`);
          const results = await rest(`analysis_results?session_id=eq.${sessionId}&select=id`);
          check(!rows.length && !runs.length && !tr.length && !results.length, 'cleanup: session, runs, transcript and results are gone');
        }
        const left = r2List(`${testUser.id}/`);
        check(left.length === 0, `cleanup: nothing left in R2 under the user (${left.length})`);
      } catch (e) {
        check(false, `cleanup of the recording failed: ${e.message}`);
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
  process.on(signal, async () => {
    log(`${signal}: stopping and cleaning up…`);
    await cleanUp();
    process.exit(130);
  });
}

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

  browser = await chromium.launch({ channel: 'msedge' });
  const context = await browser.newContext({ viewport: { width: 1366, height: 900 } });
  await context.addInitScript(([key, value]) => {
    localStorage.setItem('intellispeak.rememberMe', '1');
    localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 86400000));
    localStorage.setItem(key, value);
  }, [STORAGE_KEY, JSON.stringify(testUser.session)]);
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));

  await page.goto(`${APP}/upload`);
  await page.getByText('Drop your presentation video here').waitFor({ timeout: 60_000 });
  await page.getByTestId('upload-input').setInputFiles(CLIP);
  await page.locator('.recording-file .import-ok').waitFor({ timeout: 60_000 });
  log(`chosen: ${basename(CLIP)} · ${(await page.locator('.recording-file .small').innerText()).trim()}`);
  await page.getByLabel(/I agree/).check();
  const started = Date.now();
  await page.getByRole('button', { name: /Upload & analyze/ }).click();
  await page.getByText('Analysis has started').waitFor({ timeout: 120_000 });
  const audioIn = (Date.now() - started) / 1000;
  log(`audio in and analysis started after ${audioIn.toFixed(1)} s`);
  await page.getByText('Your recording is being analysed').waitFor({ timeout: 300_000 });
  const videoIn = (Date.now() - started) / 1000;
  log(`video in after ${videoIn.toFixed(1)} s`);
  await page.screenshot({ path: `${OUT}upload-done.png`, fullPage: true });
  check(!(await page.locator('.alert-warning, .alert-error').count()), 'the page shows no warning or error');
  check(!errors.length, `no page errors (${errors.join('; ')})`);

  const [created] = await rest(`sessions?user_id=eq.${testUser.id}&select=id,session_type,media_status,audio_key,video_key,audio_bytes,video_bytes,duration_seconds,recording_consent,recording_consent_at,retention_expires_at`);
  sessionId = created?.id;
  check(Boolean(sessionId) && created.session_type === 'upload' && created.media_status === 'ready',
    `the session is an upload with media ready (${created?.media_status})`);
  check(created?.recording_consent === true && Boolean(created?.recording_consent_at), 'consent and its time are stored');

  const objects = r2List(`${testUser.id}/${sessionId}/`);
  const audio = objects.find((o) => o.name === 'audio.wav');
  const video = objects.find((o) => o.name.startsWith('video.') || o.name.startsWith('original.'));
  check(audio && audio.type === 'audio/wav' && audio.size === Number(created.audio_bytes),
    `R2 has audio.wav (${audio?.size} bytes, ${audio?.type})`);
  check(video && video.size === Number(created.video_bytes),
    `R2 has ${video?.name} (${video?.size} bytes, ${video?.type})`);
  log(`clip ${readFileSync(CLIP).length} bytes -> video ${video?.size} bytes; length ${created.duration_seconds} s`);

  // The speech run on Modal, then the session finishing.
  let s = null;
  const runStarted = Date.now();
  let lastLabel = '';
  for (let i = 0; i < 200; i += 1) {
    [s] = await rest(`sessions?id=eq.${sessionId}&select=status,progress,progress_label,report_completed_at,overall_score`);
    if (s.progress_label !== lastLabel) {
      log(`   ${s.status} · ${s.progress}% · ${s.progress_label}`);
      lastLabel = s.progress_label;
    }
    if (!['pending', 'processing'].includes(s.status)) break;
    await sleep(3000);
  }
  const [run] = await rest(`analysis_module_runs?session_id=eq.${sessionId}&select=module,status,runner,attempts,error_code,metrics_ms,claimed_at,finished_at`);
  if (run) log(`run timings (ms): ${JSON.stringify(run.metrics_ms)}`);
  const [tr] = await rest(`transcripts?session_id=eq.${sessionId}&select=model,model_version,duration_s,words,segments,events`);
  const [res] = await rest(`analysis_results?session_id=eq.${sessionId}&select=module,status,score,error_message,metrics`);
  const notes = await rest(`notifications?user_id=eq.${testUser.id}&select=kind,link`);
  const after = `${((Date.now() - runStarted) / 1000).toFixed(0)} s after the video was in`;
  if (EXPECT) {
    check(run?.status === 'failed' && run.error_code === EXPECT && run.runner === 'modal' && run.attempts === 1,
      `the speech run failed once with ${EXPECT}, not retried (${run?.status}, ${run?.error_code}, attempts ${run?.attempts})`);
    check(!('transcribe' in (run?.metrics_ms || {})), 'no transcription was attempted (no GPU time spent on it)');
    check(!tr, 'no transcript was saved');
    const m = res?.metrics || {};
    check(res?.status === 'failed' && res.score === null && m.status === 'unavailable' && m.unavailable_reason === EXPECT
      && m.quality && typeof m.quality.speech_ratio === 'number',
    `the result says why (${m.status}, ${m.unavailable_reason}, speech ratio ${m.quality?.speech_ratio})`);
    check(s.status === 'failed' && s.progress === 100, `the session failed (${s.status}, ${s.progress}%) ${after}`);
    check(notes.some((n) => n.kind === 'analysis_failed'), `an analysis_failed notification was sent (${notes.map((n) => n.kind).join(', ')})`);
  } else {
    check(run?.module === 'speech' && run.status === 'done' && run.runner === 'modal',
      `the speech run finished on Modal (${run?.status}, ${run?.runner}, attempts ${run?.attempts}${run?.error_code ? `, ${run.error_code}` : ''})`);
    check('quality' in (run?.metrics_ms || {}), 'the quality check ran');
    check('measure' in (run?.metrics_ms || {}), `the speech measures ran (${run?.metrics_ms?.measure} ms)`);
    check('voice' in (run?.metrics_ms || {}), `pitch and loudness ran (${run?.metrics_ms?.voice} ms)`);
    const fillers = (tr?.words || []).filter((w) => w.kind === 'filler').length;
    check(tr && tr.words.length > 0, `the transcript is saved (${tr?.model} ${tr?.model_version}: ${tr?.words.length} words, ${fillers} fillers, ${tr?.segments.length} segments, ${tr?.duration_s} s)`);
    const r = res?.metrics || {};
    const subs = r.subscores || {};
    check(res?.status === 'completed' && r.schema === 'speech-result-1' && r.status === 'ok' && typeof res.score === 'number'
      && res.score === r.score && Object.keys(subs).length === 4,
    `the speech result is saved (score ${res?.score}, ${Object.entries(subs).map(([k, v]) => `${k} ${v}`).join(', ')}, ${r.scoring_version})`);
    check((r.observations || []).length <= 8 && (r.recommendations || []).length <= 3 && typeof r.summary === 'string',
      `feedback is saved (${r.observations?.length} observations, ${r.recommendations?.length} recommendations, ${r.strengths?.length} strengths)`);
    check(s.status === 'report_ready' && s.progress === 100 && Boolean(s.report_completed_at), `the session finished (${s.status}, ${s.progress}%) ${after}`);
    if (s.overall_score === null) log('overall score not set: the 20261213000000 migration is not applied yet');
    else check(Number(s.overall_score) === res?.score, `the overall score is the speech score (${s.overall_score})`);
    check(notes.some((n) => n.kind === 'report_ready' && n.link?.includes(sessionId)), `a report_ready notification was sent (${notes.map((n) => n.kind).join(', ')})`);
  }
  await context.close();
} catch (e) {
  check(false, e.message);
  for (const { name, log: out } of children) {
    const tail = out().split('\n').filter((l) => !/key|token|secret|X-Amz/i.test(l)).slice(-15).join('\n');
    if (tail) console.log(`--- ${name} (last lines) ---\n${tail}`);
  }
} finally {
  await cleanUp();
}

console.log(failures ? `${failures} check(s) failed` : 'All live upload checks passed');
process.exit(failures ? 1 : 0);
