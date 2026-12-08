// The report checks' stand-in for Supabase (REST and the Realtime socket), the API and
// R2 (report-flow.mjs, report-layout.mjs): one in-memory database per browser
// context with sample sessions in every report state. Nothing reaches a real project.

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const VIDEO = readFileSync(fileURLToPath(new URL('./fixtures/talk-1080p.mp4', import.meta.url)));
export const USER = '11111111-1111-4111-8111-111111111111';
export const id = (n) => `77777777-7777-4777-8777-00000000000${n}`;

const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
const far = Math.floor(Date.now() / 1000) + 30 * 86400;
const user = { id: USER, aud: 'authenticated', role: 'authenticated', email: 'student@example.com',
  app_metadata: {}, user_metadata: {}, created_at: '2026-11-01T00:00:00Z' };
const token = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: USER, exp: far, role: 'authenticated', aud: 'authenticated' })}.sig`;
export const session = { access_token: token, refresh_token: 'mock', token_type: 'bearer', expires_in: 30 * 86400, expires_at: far, user };
export const PROFILE = { id: USER, full_name: 'Sample Student', role: 'student', skill_level: 'beginner', presentation_goals: [],
  practice_reminders: false, cooldown_minutes: 0, concise_cues: true };

export const inDays = (d) => new Date(Date.now() + d * 86400000).toISOString();
export const row = (n, extra) => ({
  id: id(n), user_id: USER, title: `Sample talk ${n}`, session_type: 'upload', status: 'report_ready', overall_score: 84,
  duration_seconds: 494.2, progress: 100, progress_label: 'Report ready', created_at: `2026-12-0${n}T10:00:00Z`,
  report_completed_at: `2026-12-0${n}T10:03:00Z`, presentation_id: null, media_status: 'ready',
  retention_expires_at: inDays(10), ...extra,
});

export const RESULT = {
  schema: 'speech-result-1', scoring_version: 'speech-v1', status: 'ok', unavailable_reason: null, duration_s: 494.2,
  speaking_span_s: 486.9,
  quality: { confidence: 'medium', warnings: ['noisy'], speech_ratio: 0.81, snr_db: 12.1, loudness_dbfs: -23.8, clipping_ratio: 0 },
  metrics: {
    avg_wpm: { value: 132, unit: 'wpm', label: 'measured' },
    pace_consistency: { value: 76, unit: '%', label: 'measured' },
    fillers_total: { value: 7, definite: 5, contextual: 2, per_min: 0.86, label: 'measured' },
    longest_pause: { value: 2.4, unit: 's', label: 'measured' },
    pitch_variation: { value: 31.5, unit: 'Hz', label: 'measured' },
    pitch_range: { value: 5.2, unit: 'semitones', label: 'measured' },
    loudness_variation: { value: 7.9, unit: 'dB', label: 'measured' },
    hesitations: { value: 3, label: 'estimated' },
  },
  pace_segments: Array.from({ length: 11 }, (_, i) => ({ s: i * 44.9, e: (i + 1) * 44.9, wpm: [118, 128, 124, 131, 158, 140, 128, 125, 117, 120, 115][i] })),
  pace_fastest_segment: 4,
  pace_reading: 'Your pace stayed fairly even, with one faster section near the middle.',
  subscores: { pace: 92, fluency: 88, pausing: 74, vocal_variety: 83 },
  score: 84,
  summary: 'Your pace was mostly steady, with expressive vocal variation and clear pauses.',
  strengths: ['You kept a comfortable pace.', 'Your voice had good variety.'],
  observations: [
    { t: 3, t_end: 4, type: 'strong_pause', severity: 1, positive: true, text: 'Strong pause before your first point.' },
    { t: 5.5, t_end: 6.5, type: 'fast_section', severity: 2, positive: false, text: 'Pace rose to about 158 wpm here.' },
    { t: 7.5, t_end: 8, type: 'opener_run', severity: 2, positive: false, text: '“So” opened three sentences in a row.' },
  ],
  recommendations: [
    { title: 'Pause after key ideas', text: 'Add a 1 to 2 second pause after each main point.', area: 'pausing', trigger: 'few_boundary_pauses',
      exercises: ['the-power-pause', 'pause-for-emphasis'] },
    { title: 'Replace filler words', text: 'Take a quiet breath instead of saying “um”.', area: 'filler_words', trigger: 'fillers', exercises: ['filler-swap'] },
    { title: 'Slow the busy parts', text: 'Slow your fastest section by about 10%.', area: 'steady_pace', trigger: 'fast_section', exercises: [] },
  ],
};
export const UNAVAILABLE = (reason) => ({ schema: 'speech-result-1', status: 'unavailable', unavailable_reason: reason,
  quality: { confidence: 'low', warnings: [] }, score: null });
export const CATALOG = [{ id: 'the-power-pause', title: 'The power pause' }, { id: 'pause-for-emphasis', title: 'Pause for emphasis' },
  { id: 'filler-swap', title: 'Filler swap' }];

// One fake database per browser context.
export function makeDb() {
  return {
    sessions: [
      row(1), row(2, { title: 'Sample talk 2 (deleted media)', media_status: 'deleted' }),
      row(3, { status: 'processing', progress: 40, progress_label: 'Transcribing speech', overall_score: null, report_completed_at: null }),
      row(4, { status: 'failed', overall_score: null }),
      row(5, { status: 'failed', overall_score: null, title: 'Sample talk 5 (no speech)' }),
    ],
    results: {
      [id(1)]: { status: 'completed', score: 84, metrics: RESULT, error_message: null, scoring_version: 'speech-v1' },
      [id(2)]: { status: 'completed', score: 84, metrics: RESULT, error_message: null, scoring_version: 'speech-v1' },
      [id(4)]: null,
      [id(5)]: { status: 'failed', score: null, metrics: UNAVAILABLE('no_speech'), error_message: 'no_speech', scoring_version: 'speech-v1' },
    },
    runs: { [id(4)]: { status: 'failed', error_code: 'internal_error', attempts: 2 }, [id(5)]: { status: 'failed', error_code: 'no_speech', attempts: 1 } },
    sent: [],
    sockets: [],
    usage: null, // GET /api/analysis/usage; null: plenty left
  };
}

const eqParam = (url, name) => url.searchParams.get(name)?.replace(/^eq\./, '');
const inParam = (url, name) => url.searchParams.get(name)?.match(/^in\.\((.*)\)$/)?.[1].split(',').map((v) => v.replace(/"/g, ''));

export async function mock(context, db) {
  await context.route('**/*', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' };
    const json = (body, status = 200) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body), headers: cors });
    if (request.method() === 'OPTIONS' && url.hostname.endsWith('mock.test')) return route.fulfill({ status: 204, headers: cors });
    if (url.hostname === 'mock.supabase.test') {
      if (url.pathname === '/auth/v1/user') return json(user);
      if (url.pathname.startsWith('/auth/v1/token')) return json(session);
      const table = url.pathname.match(/^\/rest\/v1\/([a-z_]+)$/)?.[1];
      const one = (request.headers().accept || '').includes('vnd.pgrst.object');
      const sid = eqParam(url, 'session_id');
      let data = [];
      if (table === 'profiles') data = [PROFILE];
      if (table === 'sessions') {
        const statuses = inParam(url, 'status');
        const wanted = eqParam(url, 'id');
        data = db.sessions.filter((s) => (!wanted || s.id === wanted) && (!statuses || statuses.includes(s.status)))
          .sort((a, b) => b.created_at.localeCompare(a.created_at));
        if (url.searchParams.get('limit')) data = data.slice(0, Number(url.searchParams.get('limit')));
      }
      if (table === 'analysis_results') data = sid ? [db.results[sid]].filter(Boolean) : [];
      if (table === 'analysis_module_runs') data = sid ? [db.runs[sid]].filter(Boolean) : [];
      if (table === 'exercise_catalog') data = CATALOG.filter((c) => (inParam(url, 'id') ?? []).includes(c.id));
      if (table) db.sent.push(`GET ${table}`);
      return json(one ? data[0] ?? null : data);
    }
    if (url.hostname === 'api.mock.test') {
      const path = url.pathname.replace(/77777777-7777-4777-8777-00000000000(\d)/, ':$1');
      db.sent.push(`${request.method()} ${path}`);
      if (url.pathname === '/api/analysis/usage') {
        return json(db.usage ?? { runner: 'modal', used: 3, limit: 120, resets_at: '2027-01-01T00:00:00Z' });
      }
      const m =url.pathname.match(/^\/api\/recordings\/([0-9a-f-]+)\/(playback|retry)$/);
      if (m && m[2] === 'playback') {
        const s = db.sessions.find((x) => x.id === m[1]);
        if (s?.media_status === 'deleted') return json({ detail: 'deleted', code: 'recording_deleted' }, 410);
        return json({ url: `https://r2.mock.test/rec/${m[1]}/video.mp4?X-Amz-Signature=mock`, kind: 'video',
          expires_at: new Date(Date.now() + 3600_000).toISOString() });
      }
      if (m && m[2] === 'retry') return json({ analysis_status: 'queued' }, 202);
      return json({});
    }
    if (url.hostname === 'r2.mock.test') {
      db.sent.push('GET video');
      // R2 answers Range requests; without them the browser can't seek.
      const range = /bytes=(\d+)-(\d*)/.exec(request.headers().range || '');
      const head = { ...cors, 'content-type': 'video/mp4', 'accept-ranges': 'bytes' };
      if (!range) return route.fulfill({ status: 200, headers: head, body: VIDEO });
      const start = Number(range[1]);
      const end = range[2] ? Math.min(Number(range[2]), VIDEO.length - 1) : VIDEO.length - 1;
      return route.fulfill({ status: 206, body: VIDEO.subarray(start, end + 1),
        headers: { ...head, 'content-range': `bytes ${start}-${end}/${VIDEO.length}` } });
    }
    if (url.hostname === 'localhost') return route.continue();
    return route.abort();
  });

  // Realtime (Phoenix protocol, vsn 2.0.0): join replies with binding ids;
  // push() sends a sessions change to every channel that asked for it.
  let nextId = 1;
  await context.routeWebSocket(/mock\.supabase\.test\/realtime/, (ws) => {
    const channels = [];
    db.sockets.push({ ws, channels });
    ws.onMessage((raw) => {
      const [joinRef, ref, topic, event, payload] = JSON.parse(raw);
      if (event === 'phx_join') {
        const changes = (payload.config?.postgres_changes ?? []).map((c) => ({ ...c, id: nextId++ }));
        channels.push({ topic, joinRef, changes });
        ws.send(JSON.stringify([joinRef, ref, topic, 'phx_reply', { status: 'ok', response: { postgres_changes: changes } }]));
      } else if (ref) {
        ws.send(JSON.stringify([joinRef, ref, topic, 'phx_reply', { status: 'ok', response: {} }]));
      }
    });
  });
}

export function push(db, record, type = 'UPDATE') {
  const i = db.sessions.findIndex((s) => s.id === record.id);
  if (i >= 0) db.sessions[i] = { ...db.sessions[i], ...record };
  const full = db.sessions[i] ?? record;
  for (const { ws, channels } of db.sockets) {
    for (const ch of channels) {
      const ids = ch.changes.filter((c) => c.table === 'sessions' && (!c.filter || c.filter === `id=eq.${full.id}` || c.filter === `user_id=eq.${USER}`)).map((c) => c.id);
      if (!ids.length) continue;
      ws.send(JSON.stringify([ch.joinRef, null, ch.topic, 'postgres_changes', {
        ids, data: { type, schema: 'public', table: 'sessions', commit_timestamp: new Date().toISOString(), columns: [], record: full, old_record: { id: full.id }, errors: null },
      }]));
    }
  }
}
