// The Module 2 journey as steps shared by full-flow.mjs (mocked backends) and
// live-run.mjs (the real backend and Supabase). Each step drives the page like
// a user and records what it checked through ctx.check(ok, what).
//
// ctx: { page, base, check, shot(name), live }

import { writeFileSync } from 'node:fs';

const DECK_URL = /\/presentations\/([0-9a-f-]{36})$/;
const RENAMED = 'How students really use social media';

// Waits for the page to move on, but fails at once with the page's own message
// when it shows an error instead (rather than waiting out the whole timeout).
async function moveOn(page, url, timeout, what) {
  const alert = page.locator('.alert-error, .job-failed').first();
  await Promise.race([
    page.waitForURL(url, { timeout }),
    alert.waitFor({ timeout }).then(async () => {
      throw new Error(`${what}: the page showed "${(await alert.innerText()).trim().replace(/\s+/g, ' ')}"`);
    }),
  ]);
}

export async function briefToOutline({ page, base, check, shot }) {
  await page.goto(`${base}/presentations/new`);
  await page.locator('#topic').fill('Social media and student mental health');
  await page.locator('#duration_min').selectOption('5');
  await page.getByRole('button', { name: 'Persuade', exact: true }).click();
  await shot('flow-1-brief');
  await page.getByRole('button', { name: /Create outline/ }).click();
  await moveOn(page, /\/presentations\/[0-9a-f-]{36}\/outline$/, 60000, 'creating the outline');
  const id = page.url().match(/presentations\/([0-9a-f-]{36})\/outline/)[1];
  await page.locator('.outline-title').first().waitFor();
  const count = await page.locator('.outline-title').count();
  check(count >= 3, `brief: outline opens with ${count} slides`);
  return id;
}

// FR2.2.1: the brief is checked as the user types, and the AI's verdict on a brief
// is a normal 200 answer. Mocked backends only (the verdicts come from mock-backend.mjs).
export async function briefChecks({ page, base, check, shot }, backend) {
  const create = page.getByRole('button', { name: /Create outline/ });
  const outlineCalls = () => backend.sent.filter((s) => s.path === '/api/content/presentations/outline');
  const statuses = [];
  const consoleErrors = [];
  page.on('response', (r) => { if (r.url().endsWith('/api/content/presentations/outline')) statuses.push(r.status()); });
  // The mocked Supabase has no Realtime server, so its socket errors are left out.
  page.on('console', (m) => {
    if (m.type() === 'error' && !m.text().includes('/realtime/v1/websocket')) consoleErrors.push(m.text());
  });
  const before = outlineCalls().length;
  await page.goto(`${base}/presentations/new`);
  await page.getByText('Enter your topic to create the outline.').waitFor();
  check(await create.isDisabled(), 'brief checks: Create outline is disabled until the brief is valid, and says why');

  const topicError = async (topic, text, what) => {
    await page.locator('#topic').fill(topic);
    await page.locator('#topic-error').filter({ hasText: text }).waitFor({ timeout: 3000 });
    check(await create.isDisabled(), `brief checks: ${what} shows an inline error and blocks Create outline`);
  };
  await topicError('asdfgh', 'doesn’t look like a topic', 'keyboard mashing');
  await topicError('a123$ zdfsew', 'doesn’t look like a topic', 'a junk token and a made-up word');
  await topicError('aaaaaa bbbbbb', 'repeated letters', 'repeated letters');
  await topicError('Dalloway zdfsew', 'everyday word', 'no recognisable word and a made-up one');
  await page.locator('#topic').press('Enter');
  check(outlineCalls().length === before, 'brief checks: a blocked brief is never sent');

  for (const ok of ['COVID-19 vaccines', '5G technology', 'Pakistan ki maeeshat', 'Mrs Dalloway', 'Quaid-e-Azam']) {
    await page.locator('#topic').fill(ok);
    await page.locator('#topic-error').waitFor({ state: 'detached', timeout: 3000 });
  }
  check(await create.isEnabled(), 'brief checks: COVID-19, 5G, Roman Urdu and names-only topics pass');

  // needs_clarification: reason, suggestion chips, Generate anyway; a 200, so no console error
  await page.locator('#topic').fill('Technology in general');
  await create.click();
  const panel = page.locator('.clarify-panel');
  await panel.waitFor();
  const chips = panel.locator('button.chip');
  check(await chips.count() === 3 && (await panel.innerText()).includes('which specific aspect of technology'),
    'brief checks: needs_clarification shows the reason and 3 suggestions');
  check(statuses.at(-1) === 200 && consoleErrors.length === 0,
    `brief checks: the verdict is a 200 with no console error (${statuses.at(-1)}; ${consoleErrors.join(' | ').slice(0, 300)})`);
  check(await page.locator('.alert-error').count() === 0, 'brief checks: no error alert for a clarification');
  await shot('flow-0-clarify');
  const suggestion = (await chips.first().innerText()).trim();
  await chips.first().click();
  check(await page.locator('#topic').inputValue() === suggestion, 'brief checks: a suggestion fills the topic');
  check(await panel.getByRole('button', { name: 'Generate anyway' }).count() === 0,
    'brief checks: Generate anyway is only offered for the flagged brief');
  await page.locator('#topic').fill('Technology in general');
  await panel.getByRole('button', { name: 'Generate anyway' }).click();
  await moveOn(page, /\/presentations\/[0-9a-f-]{36}\/outline$/, 15000, 'generating anyway');
  const sent = outlineCalls().slice(-1)[0]?.body;
  check(sent?.skip_ai_check === true && sent?.topic === 'Technology in general',
    'brief checks: Generate anyway re-sends the brief with skip_ai_check');

  // invalid and rejected: blocked, no suggestions, no Generate anyway
  const blocked = async (topic, text, what) => {
    await page.goto(`${base}/presentations/new`);
    await page.locator('#topic').fill(topic);
    await create.click();
    await page.locator('.alert-error').filter({ hasText: text }).waitFor();
    check(await page.locator('.clarify-panel').count() === 0
      && await page.getByRole('button', { name: 'Generate anyway' }).count() === 0,
    `brief checks: ${what} is blocked with its message and no Generate anyway`);
  };
  await blocked('Lorem ipsum dolor sit amet', 'We couldn’t understand this topic. Please describe what your presentation is about.',
    'an invalid topic');
  await blocked('Why one group is inferior to others', 'I can’t help with this topic.', 'a rejected topic');
  check(statuses.slice(-2).every((s) => s === 200) && consoleErrors.length === 0,
    'brief checks: invalid and rejected are 200s with no console error');

  // a real server error still shows the generic message
  await page.goto(`${base}/presentations/new`);
  await page.locator('#topic').fill('Server breaks today');
  await create.click();
  await page.locator('.alert-error').filter({ hasText: 'Something went wrong. Try again.' }).waitFor();
  check(true, 'brief checks: a real 500 shows the generic error');
  check(consoleErrors.some((t) => t.includes('500')),
    'brief checks: the browser logs the real 500 (so the no-console-error checks above can see one)');

  backend.used.invalid_brief = 5;
  await page.locator('#topic').fill('Lorem ipsum dolor sit amet');
  await create.click();
  const limitText = 'You’ve sent 5 briefs that couldn’t be used today, so new outlines are paused until tomorrow.';
  await page.getByText(limitText).waitFor();
  check(true, 'brief checks: a brief sent after the 5th invalid one shows the daily limit');
  await page.waitForFunction(() => [...document.querySelectorAll('button')]
    .find((b) => b.textContent.includes('Create outline'))?.disabled, null, { timeout: 5000 });
  check(true, 'brief checks: Create outline is turned off once the limit is known');
  await page.reload();
  await page.locator('.alert-warning').waitFor();
  check((await page.locator('.alert-warning').innerText()).includes(limitText),
    'brief checks: the page shows the limit when it opens');
  await page.locator('#topic').fill('Climate change in Pakistan');
  await page.getByText('New outlines are paused until tomorrow.', { exact: true }).waitFor();
  check(await create.isDisabled(), 'brief checks: at the limit even a clear brief can’t be sent');
  const outlinesSent = backend.sent.filter((s) => s.path === '/api/content/presentations/outline').length;
  await page.locator('#topic').press('Enter');
  await page.waitForTimeout(500);
  check(backend.sent.filter((s) => s.path === '/api/content/presentations/outline').length === outlinesSent,
    'brief checks: pressing Enter at the limit sends nothing');
  backend.used.invalid_brief = 0; // a new day, for the steps after this one
}

// FR2.2.1: if the word lists don't load (an error, or more than 5 seconds), Create
// outline works anyway and the server's checks decide. Mocked backends only.
export async function briefWithoutWordLists({ page, base, check }, backend) {
  const create = page.getByRole('button', { name: /Create outline/ });
  const isWordList = (url) => url.pathname.includes('/briefWords/');
  for (const [how, handler, wait] of [
    ['a loading error', (route) => route.abort(), 2000],
    ['no answer within 5 seconds', () => {}, 9000], // never answered: the timeout gives up
  ]) {
    await page.route(isWordList, handler);
    await page.goto(`${base}/presentations/new`);
    await page.locator('#topic').fill('Dalloway zdfsew');
    await create.waitFor();
    const started = Date.now();
    await page.waitForFunction(() => {
      const button = [...document.querySelectorAll('button')].find((b) => b.textContent.includes('Create outline'));
      return button && !button.disabled;
    }, null, { timeout: wait });
    const waited = Date.now() - started;
    check(true, `no word lists (${how}): Create outline is enabled after ${(waited / 1000).toFixed(1)} s`);
    check(await page.locator('#topic-error').count() === 0,
      `no word lists (${how}): the checks that need the lists are skipped`);
    await page.locator('#topic').fill('aaaaaa bbbbbb');
    await page.locator('#topic-error').filter({ hasText: 'repeated letters' }).waitFor({ timeout: 3000 });
    check(await create.isDisabled(), `no word lists (${how}): the other checks still run`);
    await page.unroute(isWordList);
  }
  await page.locator('#topic').fill('Hunza valley');
  const sentBefore = backend.sent.filter((s) => s.path === '/api/content/presentations/outline').length;
  await create.click();
  await moveOn(page, /\/presentations\/[0-9a-f-]{36}\/outline$/, 15000, 'creating without the word lists');
  check(backend.sent.filter((s) => s.path === '/api/content/presentations/outline').length === sentBefore + 1,
    'no word lists: the brief is sent and the server checks it');
}

export async function editOutline({ page, check, shot }) {
  const field = page.getByLabel('Slide 2 title', { exact: true });
  await field.fill(RENAMED);
  await page.getByText('Saved', { exact: true }).waitFor({ timeout: 15000 });
  // The list may re-render from the server's copy after the save; give it a moment to settle.
  const value = await page.waitForFunction((want) => {
    const input = document.querySelector('input[aria-label="Slide 2 title"]');
    return input && input.value === want ? input.value : false;
  }, RENAMED, { timeout: 5000 }).then((h) => h.jsonValue()).catch(() => field.inputValue());
  check(value === RENAMED, `outline: slide 2 renamed and saved (field shows "${value}")`);
  await shot('flow-2-outline');
}

export async function writeScript({ page, check, shot }, id) {
  await page.getByRole('button', { name: /Write the script/ }).click();
  await moveOn(page, DECK_URL, 120000, 'writing the script');
  check(page.url().endsWith(`/presentations/${id}`), 'script: the finished job opens the editor');
  await page.locator('.editor-page .slide-frame').waitFor();
  await page.goto(page.url().replace(/\?.*$/, '') + '?slide=2');
  await page.locator('#slide-script').waitFor();
  check(await page.locator('#slide-title').inputValue() === RENAMED, 'editor: the renamed outline title carried into the script');
  const script = await page.locator('#slide-script').inputValue();
  check(script.split(/\s+/).length > 20, `editor: slide 2 has a script (${script.split(/\s+/).length} words)`);
  await shot('flow-3-editor');
}

export async function refine({ page, check, shot, live }) {
  const assistant = page.locator('.refine-panel .chat-assistant');
  await page.getByRole('button', { name: 'Refine with AI' }).click();
  await page.locator('#refine-message').waitFor();
  const before = await assistant.count();
  await page.locator('#refine-message').fill('Can the ending sound less formal? My audience is first-year students.');
  await page.getByRole('button', { name: 'Send' }).click();
  await page.waitForFunction((n) => document.querySelectorAll('.refine-panel .chat-assistant').length > n, before, { timeout: 60000 });
  check(true, 'chat: the AI replied');
  if (live) {
    // GEMINI_FAKE's refine reply asks a question rather than proposing a change.
    await shot('flow-4-chat');
    await page.getByRole('button', { name: 'Close the AI chat' }).click();
    return;
  }
  await page.getByRole('button', { name: 'Apply', exact: true }).click();
  await page.getByText('Applied', { exact: false }).first().waitFor();
  const script = await page.locator('#slide-script').inputValue();
  check(script.includes('that is why the 9 AM lecture feels so hard'), 'chat: Apply put the change into the script');
  await shot('flow-4-chat-applied');
  await page.getByRole('button', { name: 'Close the AI chat' }).click();
}

export async function exportDeck({ page, check }, outDir) {
  // Export is a button when the header has room, otherwise an item in the "⋯" menu.
  const button = page.getByRole('button', { name: /Export \.pptx/ });
  const click = async () => {
    if (await button.isVisible()) return button.click();
    await page.getByRole('button', { name: 'More options for this presentation' }).click();
    return page.getByRole('menuitem', { name: /Export \.pptx/ }).click();
  };
  const [download] = await Promise.all([page.waitForEvent('download', { timeout: 60000 }), click()]);
  const name = download.suggestedFilename();
  const path = `${outDir}${name}`;
  await download.saveAs(path);
  const { readFileSync } = await import('node:fs');
  const bytes = readFileSync(path);
  check(name.endsWith('.pptx') && bytes.subarray(0, 2).toString() === 'PK', `export: downloaded ${name} (${bytes.length} bytes)`);
}

export async function importWithNotes({ page, base, check, shot }, file) {
  await page.goto(`${base}/presentations/import`);
  await page.getByText('Drag your PowerPoint file here').waitFor();
  await page.locator('input[type=file]').setInputFiles(file);
  await page.getByText(/slides · speaker notes on/).waitFor({ timeout: 60000 });
  await page.getByRole('radio', { name: /Use my speaker notes/ }).check();
  await shot('flow-5-import');
  await page.getByRole('button', { name: /^Import/ }).click();
  await moveOn(page, DECK_URL, 60000, 'importing');
  await page.getByRole('heading', { name: 'From your file' }).waitFor();
  check(true, 'import: the deck opens in the editor with its text read-only');
  const script = await page.locator('#slide-script').inputValue();
  check(script.length > 10, `import: slide 1's script came from its speaker notes ("${script.slice(0, 40)}…")`);
  await shot('flow-6-imported');
}

const overall = (page) => page.locator('#overall-progress').innerText();

async function tick(page, checkbox) {
  const saved = page.waitForResponse((r) => r.url().includes('/rest/v1/user_exercises') && r.request().method() === 'PATCH');
  await checkbox.check();
  const res = await saved;
  const body = await res.text().catch(() => '');
  const ok = res.ok() && body.includes('exercise_id');
  if (!ok) console.log(`   ! tick not saved: ${res.status()} ${body.slice(0, 200)}`);
  return ok;
}

export async function exercises({ page, base, check, shot }) {
  await page.goto(`${base}/exercises`);
  await page.locator('.focus-area h2').first().waitFor({ timeout: 30000 });
  const areas = await page.locator('.focus-area h2').allInnerTexts();
  const start = await overall(page);
  check(areas.length === 3 && /^0 of 9 done$/.test(start), `exercises: 3 focus areas, ${start} (${areas.join(', ')})`);

  const first = page.locator('.focus-area').first();
  const boxes = first.locator('input[type=checkbox]');
  check(await tick(page, boxes.nth(0)), 'exercises: a tick is saved');
  check(await overall(page) === '1 of 9 done', 'exercises: overall progress updates at once');
  await page.reload();
  await page.locator('.focus-area h2').first().waitFor();
  check(await page.locator('.focus-area').first().locator('input[type=checkbox]').nth(0).isChecked()
    && await overall(page) === '1 of 9 done', 'exercises: the tick survives a reload');

  await tick(page, boxes.nth(1));
  await tick(page, boxes.nth(2));
  await shot('flow-7-exercises-done');
  const more = first.getByRole('button', { name: 'Get 3 more' });
  check(await more.isVisible(), 'exercises: "Get 3 more" appears once an area is done');
  await more.click();
  await page.waitForFunction(() => document.querySelector('.focus-area').querySelectorAll('input[type=checkbox]').length > 3);
  const n = await first.locator('input[type=checkbox]').count();
  check(n > 3 && !(await first.locator('input[type=checkbox]').nth(3).isChecked()), `exercises: ${n - 3} new ${n - 3 === 1 ? "exercise" : "exercises"} added`);
  await shot('flow-8-exercises-more');
}

export function writeReport(path, lines) {
  writeFileSync(path, `${lines.join('\n')}\n`);
}
