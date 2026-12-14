// End-to-end run with mocked backends (spec 10.1, phase 8): brief → outline
// edit → script → editor → chat apply → export download; import with speaker
// notes; tick an exercise, reload, get 3 more. Every Supabase and API call is
// answered by mock-backend.mjs, so nothing reaches a real project.
//
//   1. VITE_SUPABASE_URL=https://mock.supabase.test VITE_SUPABASE_ANON_KEY=mock \
//      VITE_API_BASE_URL=https://api.mock.test npx vite --port 5199 --strictPort
//   2. node e2e/full-flow.mjs          (screenshots go to e2e/screenshots/)
//
// live-run.mjs runs the same steps against the real backend and Supabase.

import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { chromium } from '@playwright/test';
import { Backend, signedInContext } from './mock-backend.mjs';
import * as steps from './flow-steps.mjs';

const BASE = process.env.EDITOR_URL || 'http://localhost:5199';
const OUT = fileURLToPath(new URL('./screenshots/', import.meta.url));
mkdirSync(OUT, { recursive: true });

let failures = 0;
const check = (ok, what) => {
  console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`);
  if (!ok) failures += 1;
};

const browser = await chromium.launch({ channel: 'msedge' });
const backend = new Backend();
const context = await signedInContext(browser, backend, { viewport: { width: 1366, height: 900 }, acceptDownloads: true });
const page = await context.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push(e.message));
const ctx = { page, base: BASE, check, live: false, shot: (name) => page.screenshot({ path: `${OUT}${name}.png`, fullPage: true }) };

try {
  const id = await steps.briefToOutline(ctx);
  const brief = backend.sent.find((s) => s.path === '/api/content/presentations/outline')?.body;
  check(brief?.duration_min === 5 && brief?.goal === 'persuade', `brief: sent ${JSON.stringify(brief)}`);
  await steps.editOutline(ctx);
  check(backend.sent.some((s) => s.method === 'PATCH' && s.path.includes('presentation_slides') && s.body?.title),
    'outline: the title went to presentation_slides');
  await steps.writeScript(ctx, id);
  await steps.refine(ctx);
  await steps.exportDeck(ctx, OUT);
  await steps.importWithNotes(ctx, {
    name: 'Sleep and screens.pptx',
    mimeType: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
    buffer: Buffer.from('PK\u0003\u0004 sample'),
  });
  const commit = backend.sent.find((s) => s.path.endsWith('/commit'))?.body;
  check(commit?.script_mode === 'notes' && !('duration_min' in commit), `import: commit sent ${JSON.stringify(commit)}`);
  await steps.exercises(ctx);
  const ticks = backend.sent.filter((s) => s.path.startsWith('/rest/v1/user_exercises'));
  check(ticks.length === 3 && ticks.every((s) => Object.keys(s.body).join() === 'completed_at'),
    'exercises: ticks change only completed_at');
  await steps.briefChecks(ctx, backend);
  await steps.briefWithoutWordLists(ctx, backend);
} catch (err) {
  check(false, `stopped: ${err.message.split('\n')[0]}`);
  await page.screenshot({ path: `${OUT}flow-stopped.png`, fullPage: true });
}
check(!errors.length, `no page errors (${errors.join('; ')})`);

await browser.close();
console.log(failures ? `${failures} check(s) failed` : 'All full-flow checks passed');
process.exit(failures ? 1 : 0);
