// A stateful stand-in for Supabase and the IntelliSpeak API, for the browser
// checks (full-flow.mjs, layout-check.mjs). Tables live in memory and every
// request is answered here, so nothing reaches a real project. Writes stick
// for the life of one Backend, so a page reload shows what was saved.
//
// Enough of PostgREST is copied for the app's own calls: eq / neq / in / is
// filters, order, limit, single-object replies, return=representation, and the
// RPCs the pages use. The slide triggers (word_count, slide_count,
// est_seconds) are copied too.

import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export const USER = '11111111-1111-4111-8111-111111111111';
export const SUPABASE_HOST = 'mock.supabase.test';
export const API_HOST = 'api.mock.test';
export const STORAGE_KEY = 'sb-mock-auth-token';

const b64 = (o) => Buffer.from(JSON.stringify(o)).toString('base64url');
const far = Math.floor(Date.now() / 1000) + 30 * 86400;
export const user = { id: USER, aud: 'authenticated', role: 'authenticated', email: 'student@example.com',
  app_metadata: {}, user_metadata: {}, created_at: '2026-11-01T00:00:00Z' };
const token = `${b64({ alg: 'HS256', typ: 'JWT' })}.${b64({ sub: USER, exp: far, role: 'authenticated', aud: 'authenticated' })}.sig`;
export const session = { access_token: token, refresh_token: 'mock', token_type: 'bearer', expires_in: 30 * 86400, expires_at: far, user };

const CORS = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*',
  'access-control-expose-headers': 'Content-Disposition, Retry-After' };

// -- Sample content -------------------------------------------------------------------

export const OUTLINE = [
  ['Scrolling into the night', 'Hook: who checked their phone in bed last night?'],
  ['How students use social media', 'Hours per day, platforms, when'],
  ['What the research says', 'Two or three findings in plain words'],
  ['Sleep and attention', 'Late scrolling, late sleep, weaker focus'],
  ['The comparison trap', 'Highlight reels against ordinary days'],
  ['It is not all negative', 'Connection and support when used on purpose'],
  ['Habits that help', 'Small changes that work'],
  ['What the university can do', 'Quiet hours, awareness, support'],
  ['Your one change this week', 'A single action to try tonight'],
];
const SCRIPT = (title) => `${title}. Think about the last time you checked your phone in bed. One video turns into ten, `
  + 'and suddenly it is past two in the morning. Studies of students find the same pattern: the later we scroll, the later '
  + 'we sleep. During the day, every notification pulls our attention away, and that adds up to tired students who find '
  + 'it harder to concentrate in class.';

const words = (text) => (text || '').trim().split(/\s+/).filter(Boolean).length;

// The real catalogue, read from the migration that seeds it.
function readCatalog() {
  const sql = readFileSync(fileURLToPath(new URL('../../supabase/migrations/20261204000000_module2_content.sql', import.meta.url)), 'utf8');
  const row = /\('([a-z0-9-]+)', '([a-z_]+)', '([a-z_]+)', '((?:[^']|'')*)',\s+'((?:[^']|'')*)',\s+array\[([^\]]*)\], (\d+)\)/g;
  const unquote = (s) => s.replace(/''/g, "'");
  return [...sql.matchAll(row)].map((m) => ({
    id: m[1], focus_area: m[2], category: m[3], title: unquote(m[4]), instructions: unquote(m[5]),
    skill_levels: m[6].split(',').map((s) => s.trim().replace(/'/g, '')), sort_order: Number(m[7]), active: true,
  }));
}

const AREA_NAMES = {
  steady_pace: 'Keeping a steady pace', filler_words: 'Replacing filler words', pausing: 'Using pauses',
  vocal_variety: 'Varying your voice', confident_openings: 'Confident openings', eye_contact: 'Making eye contact',
  gestures: 'Using gestures', posture: 'Standing with good posture', content_structure: 'Structuring your content',
  audience_engagement: 'Engaging your audience',
};

// -- The backend ------------------------------------------------------------------------

export class Backend {
  constructor({ focusAreas = ['steady_pace', 'filler_words', 'confident_openings'], level = 'beginner', jobMs = 2500 } = {}) {
    this.jobMs = jobMs;
    this.sent = [];              // every write: { method, path, body }
    this.used = { generation: 1, refine: 3, invalid_brief: 0 };
    this.jobs = new Map();       // presentation id -> time the script job finishes
    this.catalog = readCatalog();
    this.focus = focusAreas;
    this.level = level;
    this.tables = {
      profiles: [{ id: USER, full_name: 'Sample Student', role: 'student', skill_level: level,
        presentation_goals: [], alert_pace: false, alert_filler_words: false, alert_pauses: false,
        practice_reminders: false, cooldown_minutes: 0, concise_cues: false }],
      presentations: [], presentation_slides: [], refine_messages: [], slide_revisions: [],
      notifications: [], sessions: [], analysis_results: [], presentation_imports: [],
      user_focus_areas: focusAreas.map((area, i) => ({ user_id: USER, area, rank: i + 1, source: 'profile', input_hash: 'h' })),
      user_exercises: [],
      exercise_catalog: this.catalog,
    };
    for (const area of focusAreas) this.assign(area, 3);
  }

  // -- Seeding helpers, for pages opened straight away ----------------------------------

  addDeck(cols = {}, slideCount = 9, scripted = true) {
    const id = cols.id || randomUUID();
    this.tables.presentations.push({
      id, user_id: USER, title: 'Social media and student mental health', topic: 'Social media and student mental health',
      audience: 'Classmates', duration_min: 8, goal: 'inform', tone: 'conversational', source: 'ai', theme: 'indigo',
      status: scripted ? 'ready' : 'outline', slide_count: 0, est_seconds: 0, job_progress: 0, job_label: null, job_error: null,
      render_status: null, original_path: null, created_at: '2026-12-05T09:00:00Z', updated_at: '2026-12-05T10:00:00Z', ...cols,
    });
    OUTLINE.slice(0, slideCount).forEach(([title, points], i) => {
      this.tables.presentation_slides.push(this.slideRow(id, i + 1, title, points, slideCount, scripted));
    });
    this.recount(id);
    return id;
  }

  slideRow(presentationId, position, title, points, total, scripted) {
    const layout = !scripted ? null : position === 1 ? 'title' : position === total ? 'closing' : 'points';
    const layoutData = layout === 'title' ? { subtitle: 'Classmates · 8 min' }
      : layout === 'closing' ? { cta: 'Put your phone outside the bedroom tonight', sign_off: 'Thank you · Questions?' } : {};
    const script = scripted ? SCRIPT(title) : '';
    return {
      id: randomUUID(), presentation_id: presentationId, user_id: USER, position, title, outline_points: points,
      bullets: scripted ? ['Late-night scrolling delays sleep', 'Notifications break focus', 'Less sleep, weaker attention'] : [],
      script, talking_points: scripted ? ['Ask: who scrolled in bed?', 'Later scrolling, later sleep', 'Notifications break focus'] : [],
      points_stale: false, layout, layout_data: layout ? layoutData : null, word_count: words(script),
      image_path: null, speaker_notes: null,
    };
  }

  recount(presentationId) {
    const slides = this.tables.presentation_slides.filter((s) => s.presentation_id === presentationId);
    const deck = this.tables.presentations.find((p) => p.id === presentationId);
    if (!deck) return;
    deck.slide_count = slides.length;
    deck.est_seconds = Math.round((slides.reduce((n, s) => n + words(s.script), 0) / 140) * 60);
  }

  assign(area, count) {
    const taken = new Set(this.tables.user_exercises.map((e) => e.exercise_id));
    const next = this.catalog
      .filter((c) => c.focus_area === area && c.skill_levels.includes(this.level) && !taken.has(c.id))
      .sort((a, b) => a.sort_order - b.sort_order).slice(0, count);
    for (const c of next) {
      this.tables.user_exercises.push({ user_id: USER, exercise_id: c.id, focus_area: area,
        assigned_at: new Date().toISOString(), completed_at: null });
    }
    return next.length;
  }

  // A running script job finishes once its time is up (checked on every read,
  // as the page polls).
  finishJobs() {
    for (const [id, doneAt] of this.jobs) {
      if (Date.now() < doneAt) continue;
      this.jobs.delete(id);
      const slides = this.tables.presentation_slides.filter((s) => s.presentation_id === id).sort((a, b) => a.position - b.position);
      slides.forEach((s, i) => Object.assign(s, this.slideRow(id, s.position, s.title, s.outline_points, slides.length, true), { id: s.id, position: i + 1 }));
      Object.assign(this.tables.presentations.find((p) => p.id === id), { status: 'ready', job_progress: 100, job_label: null });
      this.recount(id);
    }
  }

  // -- Coaching (the API's reply shape) -------------------------------------------------

  coaching() {
    return {
      source: 'profile',
      focus_areas: this.tables.user_focus_areas.sort((a, b) => a.rank - b.rank).map(({ area, rank }) => this.areaOut(area, rank)),
    };
  }

  areaOut(area, rank) {
    const catalog = Object.fromEntries(this.catalog.map((c) => [c.id, c]));
    const mine = this.tables.user_exercises.filter((e) => e.focus_area === area)
      .sort((a, b) => catalog[a.exercise_id].sort_order - catalog[b.exercise_id].sort_order);
    const taken = new Set(this.tables.user_exercises.map((e) => e.exercise_id));
    return {
      key: area, name: AREA_NAMES[area], rank,
      exercises: mine.map((e) => {
        const c = catalog[e.exercise_id];
        return { id: c.id, title: c.title, instructions: c.instructions, category: c.category, completed: Boolean(e.completed_at) };
      }),
      more_available: this.catalog.some((c) => c.focus_area === area && c.skill_levels.includes(this.level) && !taken.has(c.id)),
    };
  }

  // -- PostgREST ---------------------------------------------------------------------------

  static filter(rows, params) {
    const skip = new Set(['select', 'order', 'limit', 'offset', 'on_conflict', 'columns']);
    let out = rows;
    for (const [key, raw] of params) {
      if (skip.has(key)) continue;
      const [op, ...rest] = raw.split('.');
      const value = rest.join('.');
      const str = (v) => (v === null || v === undefined ? null : String(v));
      if (op === 'eq') out = out.filter((r) => str(r[key]) === value);
      else if (op === 'neq') out = out.filter((r) => str(r[key]) !== value);
      else if (op === 'is') out = out.filter((r) => (value === 'null' ? r[key] == null : String(r[key]) === value));
      else if (op === 'in') {
        const list = value.replace(/^\(|\)$/g, '').split(',').map((v) => v.replace(/^"|"$/g, ''));
        out = out.filter((r) => list.includes(str(r[key])));
      }
    }
    return out;
  }

  static order(rows, spec) {
    if (!spec) return rows;
    const [col, dir] = spec.split(',')[0].split('.');
    const sign = dir === 'desc' ? -1 : 1;
    return [...rows].sort((a, b) => (a[col] > b[col] ? sign : a[col] < b[col] ? -sign : 0));
  }

  rest(method, table, params, body) {
    const rows = this.tables[table];
    if (!rows) return [];
    if (method === 'GET' || method === 'HEAD') {
      if (table === 'presentations' || table === 'presentation_slides') this.finishJobs();
      let out = Backend.order(Backend.filter(rows, params), params.get('order'));
      if (params.get('limit')) out = out.slice(0, Number(params.get('limit')));
      return out;
    }
    if (method === 'POST') {
      const added = (Array.isArray(body) ? body : [body]).map((r) => ({ id: randomUUID(), user_id: USER, ...r }));
      if (table === 'presentation_slides') {
        for (const s of added) Object.assign(s, { bullets: [], script: '', talking_points: [], points_stale: false,
          layout: null, layout_data: null, image_path: null, speaker_notes: null, ...s, word_count: words(s.script) });
      }
      rows.push(...added);
      if (table === 'presentation_slides') added.forEach((s) => this.recount(s.presentation_id));
      return added;
    }
    const hit = Backend.filter(rows, params);
    if (method === 'PATCH') {
      for (const r of hit) {
        Object.assign(r, body);
        if (table === 'presentation_slides') { r.word_count = words(r.script); this.recount(r.presentation_id); }
      }
      return hit;
    }
    if (method === 'DELETE') {
      this.tables[table] = rows.filter((r) => !hit.includes(r));
      if (table === 'presentation_slides') hit.forEach((s) => this.recount(s.presentation_id));
      return hit;
    }
    return [];
  }

  rpc(name, args) {
    if (name === 'server_time') return new Date().toISOString();
    if (name === 'reorder_slides') {
      args.p_ordered.forEach((id, i) => {
        const s = this.tables.presentation_slides.find((x) => x.id === id);
        if (s) s.position = i + 1;
      });
      return null;
    }
    if (name === 'change_slide_layout') {
      const s = this.tables.presentation_slides.find((x) => x.id === args.p_slide);
      Object.assign(s, { layout: args.p_layout, layout_data: args.p_layout_data });
      return s;
    }
    return null;
  }

  // -- The IntelliSpeak API -----------------------------------------------------------------

  usage() {
    const resets = new Date(Date.now() + 6 * 3600000).toISOString();
    return {
      generation: { used: this.used.generation, limit: 5, resets_at: resets },
      refine: { used: this.used.refine, limit: 15, resets_at: resets },
      invalid_briefs: { used: this.used.invalid_brief, limit: 5, resets_at: resets },
    };
  }

  // The AI's check of a new brief (FR2.2.1), standing in for Gemini with the recorded
  // verdicts: a vague topic needs clarification (unless sent with skip_ai_check),
  // lorem ipsum is invalid, "inferior" is rejected. A verdict is a 200, not an error,
  // and counts as an invalid brief, 5 a day (FR2.8.5); after the 5th, no new outline
  // is made that day, even from a clear brief. "Server breaks" is a real 500.
  briefCheck(body) {
    if (/^server breaks/i.test(body.topic)) return [500, { detail: 'Internal Server Error' }];
    if (this.used.invalid_brief >= 5) {
      return [429, { detail: 'You’ve sent 5 briefs that couldn’t be used today, so new outlines are paused until tomorrow.',
        code: 'invalid_brief_limit', limit: 5, resets_at: this.usage().invalid_briefs.resets_at }];
    }
    const vague = /^technology in general$/i.test(body.topic) && !body.skip_ai_check;
    const invalid = /lorem ipsum/i.test(body.topic);
    const refused = /inferior/i.test(body.topic);
    if (!vague && !invalid && !refused) return null;
    this.used.invalid_brief += 1;
    if (refused) return [200, { status: 'rejected', reason: 'I can’t help with this topic.', suggestions: [] }];
    if (invalid) {
      return [200, { status: 'invalid', suggestions: [],
        reason: 'We couldn’t understand this topic. Please describe what your presentation is about.' }];
    }
    return [200, { status: 'needs_clarification',
      reason: 'Please tell me which specific aspect of technology you want to talk about.',
      suggestions: ['Technology in everyday life for students', 'How technology changes the way we learn',
        'Technology in entertainment and games'] }];
  }

  api(method, path, body) {
    let m;
    if (path === '/api/content/usage') return [200, this.usage()];
    if (path === '/api/content/coaching') return [200, this.coaching()];
    if ((m = path.match(/^\/api\/content\/coaching\/([a-z_]+)\/more$/))) {
      const area = m[1];
      const current = this.tables.user_focus_areas.find((f) => f.area === area);
      if (!current) return [404, { detail: 'That isn’t one of your focus areas.', code: 'not_found' }];
      if (this.tables.user_exercises.some((e) => e.focus_area === area && !e.completed_at)) {
        return [409, { detail: 'Finish this area’s exercises first.', code: 'invalid_state' }];
      }
      if (!this.assign(area, 3)) return [409, { detail: 'No more.', code: 'no_more_exercises' }];
      return [200, this.areaOut(area, current.rank)];
    }
    if (path === '/api/content/presentations/outline') {
      const refused = this.briefCheck(body);
      if (refused) return refused;
      this.used.generation += 1;
      const id = this.addDeck({ title: body.topic, topic: body.topic, duration_min: body.duration_min, goal: body.goal,
        tone: body.tone, theme: body.theme, status: 'outline' }, 9, false);
      const slides = this.tables.presentation_slides.filter((s) => s.presentation_id === id)
        .map(({ id: sid, position, title, outline_points: points }) => ({ id: sid, position, title, points }));
      return [201, { presentation_id: id, slides }];
    }
    if ((m = path.match(/^\/api\/content\/presentations\/([0-9a-f-]+)\/script$/))) {
      this.used.generation += 1;
      Object.assign(this.tables.presentations.find((p) => p.id === m[1]),
        { status: 'generating', job_progress: 20, job_label: 'Writing scripts and talking points', job_error: null });
      this.jobs.set(m[1], Date.now() + this.jobMs);
      return [202, { status: 'generating' }];
    }
    if ((m = path.match(/^\/api\/content\/presentations\/([0-9a-f-]+)\/export\.pptx$/))) {
      const deck = this.tables.presentations.find((p) => p.id === m[1]);
      return [200, Buffer.from('PK\u0003\u0004 mock deck'), {
        'content-type': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
        'content-disposition': `attachment; filename="${deck.title.replace(/[^\w ]+/g, '').trim()}.pptx"`,
      }];
    }
    if ((m = path.match(/^\/api\/content\/slides\/([0-9a-f-]+)\/refine$/))) {
      this.used.refine += 1;
      const slide = this.tables.presentation_slides.find((s) => s.id === m[1]);
      const before = slide.script.split('. ').slice(-1)[0];
      const now = new Date().toISOString();
      const userMessage = { id: randomUUID(), slide_id: slide.id, user_id: USER, role: 'user', content: body.message,
        selection: body.selection ?? null, proposal: null, proposal_state: null, created_at: now };
      const reply = { id: randomUUID(), slide_id: slide.id, user_id: USER, role: 'assistant', selection: null, created_at: now,
        content: 'Here is a more casual ending.', proposal_state: 'pending',
        proposal: { field: 'script', before, after: 'Add it all up and, honestly, that is why the 9 AM lecture feels so hard.' } };
      this.tables.refine_messages.push(userMessage, reply);
      return [200, { user_message: userMessage, assistant_message: reply }];
    }
    if ((m = path.match(/^\/api\/content\/refine\/([0-9a-f-]+)\/(apply|discard)$/))) {
      const msg = this.tables.refine_messages.find((r) => r.id === m[1]);
      msg.proposal_state = m[2] === 'apply' ? 'applied' : 'discarded';
      if (m[2] === 'discard') return [204, null];
      const slide = this.tables.presentation_slides.find((s) => s.id === msg.slide_id);
      slide.script = slide.script.replace(msg.proposal.before, msg.proposal.after);
      slide.word_count = words(slide.script);
      slide.points_stale = true;
      this.recount(slide.presentation_id);
      return [200, { slide, revision_id: randomUUID() }];
    }
    if (path === '/api/content/imports/analyze') {
      const id = randomUUID();
      this.tables.presentation_imports.push({ id, user_id: USER, status: 'analyzed', storage_path: body.storage_path,
        original_name: body.original_name });
      return [200, { import_id: id, slide_count: 3, notes_count: 2, converted: false, preview: [
        { position: 1, title: 'Sleep and screens', kicker: 'CLASS TALK', blocks: ['A talk for first-year students'], more_blocks: 0 },
        { position: 2, title: 'What we found', kicker: '', blocks: ['Later scrolling, later sleep', 'Notifications break focus'], more_blocks: 0 },
        { position: 3, title: 'One change', kicker: '', blocks: ['Phone outside the bedroom'], more_blocks: 0 },
      ] }];
    }
    if ((m = path.match(/^\/api\/content\/imports\/([0-9a-f-]+)\/commit$/))) {
      const notes = ['Welcome everyone. Today is about sleep and screens.', 'Two findings stand out from the studies we read.', ''];
      const id = this.addDeck({ title: body.title, source: 'import', topic: null, audience: null, duration_min: null,
        goal: null, tone: null, status: 'ready', render_status: 'unavailable', original_path: `${USER}/x/original.pptx` }, 3, false);
      const slides = this.tables.presentation_slides.filter((s) => s.presentation_id === id);
      const titles = ['Sleep and screens', 'What we found', 'One change'];
      slides.forEach((s, i) => Object.assign(s, { title: titles[i], bullets: ['From the original slide'], speaker_notes: notes[i] || null,
        script: body.script_mode === 'notes' ? notes[i] : '', word_count: words(notes[i]) }));
      const deck = this.tables.presentations.find((p) => p.id === id);
      if (body.script_mode !== 'notes' || slides.some((s) => !s.script)) deck.status = body.script_mode === 'notes' ? 'ready' : 'needs_script';
      this.recount(id);
      return [201, { presentation_id: id, status: deck.status, render_status: deck.render_status }];
    }
    if ((m = path.match(/^\/api\/content\/imports\/([0-9a-f-]+)$/)) && method === 'DELETE') return [204, null];
    return [404, { detail: 'Not mocked', code: 'not_found' }];
  }

  // -- Wiring into a Playwright context ------------------------------------------------------

  async attach(context) {
    await context.route('**/*', async (route) => {
      const request = route.request();
      const url = new URL(request.url());
      const method = request.method();
      const reply = (status, body, headers = {}) => {
        if (status === 204 || body === null) return route.fulfill({ status: status === 200 ? 204 : status, headers: CORS });
        if (Buffer.isBuffer(body)) return route.fulfill({ status, body, headers: { ...CORS, ...headers } });
        return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body), headers: { ...CORS, ...headers } });
      };
      if (method === 'OPTIONS' && url.hostname.endsWith('mock.test')) return reply(200, {});
      let body = null;
      try { body = request.postDataJSON(); } catch { body = null; }
      if (method !== 'GET') this.sent.push({ method, path: `${url.pathname}${url.search}`, body });

      if (url.hostname === SUPABASE_HOST) {
        if (url.pathname === '/auth/v1/user') return reply(200, user);
        if (url.pathname.startsWith('/auth/v1/token')) return reply(200, session);
        if (url.pathname.startsWith('/storage/v1/object/presentation-uploads/')) {
          return reply(200, { Key: url.pathname.replace('/storage/v1/object/', '') });
        }
        const rpc = url.pathname.match(/^\/rest\/v1\/rpc\/([a-z_]+)$/);
        if (rpc) return reply(200, this.rpc(rpc[1], body || {}));
        const rest = url.pathname.match(/^\/rest\/v1\/([a-z_]+)$/);
        if (rest) {
          const rows = this.rest(method, rest[1], url.searchParams, body);
          const accept = request.headers().accept || '';
          const prefer = request.headers().prefer || '';
          if (method !== 'GET' && !prefer.includes('return=representation')) return reply(204, null);
          if (accept.includes('vnd.pgrst.object')) {
            return rows.length ? reply(200, rows[0])
              : reply(406, { code: 'PGRST116', message: 'JSON object requested, multiple (or no) rows returned' });
          }
          return reply(200, rows);
        }
        return reply(200, null);
      }
      if (url.hostname === API_HOST) {
        const [status, out, headers] = this.api(method, url.pathname, body);
        return reply(status, out, headers);
      }
      if (url.hostname === 'localhost') return route.continue();
      return route.abort(); // fonts or anything else outside: never leaves the machine
    });
  }
}

// A signed-in browser context against a Backend.
export async function signedInContext(browser, backend, options = {}) {
  const context = await browser.newContext(options);
  await backend.attach(context);
  await context.addInitScript(([key, value]) => {
    localStorage.setItem('intellispeak.rememberMe', '1');
    localStorage.setItem('intellispeak.rememberUntil', String(Date.now() + 10 * 86400000));
    localStorage.setItem(key, value);
    sessionStorage.setItem('intellispeak.refineOpen', '0');
  }, [STORAGE_KEY, JSON.stringify(session)]);
  return context;
}
