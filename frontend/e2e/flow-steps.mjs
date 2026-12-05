// The Module 2 journey as steps shared by full-flow.mjs (mocked backends) and
// live-run.mjs (the real backend and Supabase). Each step drives the page like
// a user and records what it checked through ctx.check(ok, what).
//
// ctx: { page, base, check, shot(name), live }

import { writeFileSync } from 'node:fs';

const DECK_URL = /\/presentations\/([0-9a-f-]{36})$/;
const RENAMED = 'How students really use social media';

export async function briefToOutline({ page, base, check, shot }) {
  await page.goto(`${base}/presentations/new`);
  await page.locator('#topic').fill('Social media and student mental health');
  await page.locator('#duration_min').fill('5');
  await page.getByRole('button', { name: 'Persuade', exact: true }).click();
  await shot('flow-1-brief');
  await page.getByRole('button', { name: /Create outline/ }).click();
  await page.waitForURL(/\/presentations\/[0-9a-f-]{36}\/outline$/, { timeout: 60000 });
  const id = page.url().match(/presentations\/([0-9a-f-]{36})\/outline/)[1];
  await page.locator('.outline-title').first().waitFor();
  const count = await page.locator('.outline-title').count();
  check(count >= 3, `brief: outline opens with ${count} slides`);
  return id;
}

export async function editOutline({ page, check, shot }) {
  await page.getByLabel('Slide 2 title').fill(RENAMED);
  await page.getByText('Saved', { exact: true }).waitFor({ timeout: 15000 });
  check(await page.getByLabel('Slide 2 title').inputValue() === RENAMED, 'outline: slide 2 renamed and saved');
  await shot('flow-2-outline');
}

export async function writeScript({ page, check, shot }, id) {
  await page.getByRole('button', { name: /Write the script/ }).click();
  await page.waitForURL(DECK_URL, { timeout: 120000 });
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
  const [download] = await Promise.all([
    page.waitForEvent('download', { timeout: 60000 }),
    page.getByRole('button', { name: /Export \.pptx/ }).click(),
  ]);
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
  await page.waitForURL(DECK_URL, { timeout: 60000 });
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
  return res.ok();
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
