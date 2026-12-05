# IntelliSpeak: Module 2 Implementation Report

**Module:** AI-Powered Coaching and Content Development (SRS Module 2: FE-1 to FE-7, mockups M2-1 to M2-7)
**Branch:** `module-2`, committed (not yet merged into `main`)
**Date:** 5 December 2026
**Specification:** `docs/module-2/MODULE2_SPEC.md` (updated as each phase was built)

---

## 1. Summary

Module 2 is implemented in all eight phases of the build plan (spec 10.1). It covers:

- **AI presentations:** a short brief becomes an outline the user edits, then a full script timed to the talk length, written with Gemini on the free plan.
- **Designed slides:** AI decks use 4 themes and 6 slide layouts, shown live in the editor and exported to PowerPoint.
- **Editor (M2-4):** autosave, add, remove and reorder slides, version history with restore, talking points.
- **AI chat:** a chat per slide that proposes one change at a time, which the user applies or discards.
- **PowerPoint import (M2-5):** upload a `.pptx` (or `.ppt`, with LibreOffice), see the text that was found, and choose an AI script, the speaker notes, or no script. Imported slides are shown as pictures of the original.
- **Exercises (M2-6):** up to 3 focus areas with exercises from a reviewed catalogue, ticked off as they are done, with "Get 3 more".
- **Navigation:** the new sidebar and breadcrumbs, and a "Next step" card on the dashboard.
- **Daily limits:** 5 generations and 15 chat messages per user per day, plus a project-wide guard, so the shared free plan is never overrun.

| Check | Result |
| --- | --- |
| Backend tests (pytest) | 627 passed (42 before Module 2), including database tests on a throwaway Postgres |
| Frontend tests (vitest) | 182 passed (22 before Module 2) |
| Frontend production build | Succeeds |
| Full journey in the browser, mocked backends | Passed: brief, outline edit, script, editor, chat apply, export download, import with notes, ticking exercises and reloading, "Get 3 more" |
| Layout check, 7 pages at 1920, 1366, 820 and 390 px and 200% zoom | All 35 combinations pass: no sideways scrolling, cut-off controls, controls under 24 px or page errors |
| Live journey against the real Supabase project | Passed twice in a row on 5 December 2026, with nothing left behind (section 8) |
| 10-brief prompt check with the real Gemini API | Harness ready and tested; not yet run, waiting for room in the free plan's daily limit (section 8) |
| Database migrations | 8 new, all applied to the live project and checked against the local files (section 11) |

Size of the change: 21 files modified (about 1,450 lines added, 120 removed, not counting `package-lock.json`) and about 150 new files (about 21,500 lines, of which about 8,900 are tests and browser checks), plus the specification and mockups in `docs/module-2/`.

---

## 2. Starting point and agreed decisions

Module 1 (sign-in, profile, dashboard, notifications, cooldown) was merged into `main`. Module 2 was specified in `docs/module-2/MODULE2_SPEC.md` before any code was written, and built phase by phase on the branch `module-2`. At the start of each phase I listed the files to change and any unclear points, and asked the project owner only about genuine choices.

Decisions in the specification (section 1):

| Topic | Decision |
| --- | --- |
| AI provider | Gemini, free plan, through the `google-genai` Python SDK |
| Generation flow | Two steps: outline first (the user edits it), then the whole script in one call |
| Script storage | Per slide, so the Module 3 teleprompter can follow the slides |
| Refinement | A saved chat per slide; each AI reply proposes at most one change |
| Exercises | A fixed, reviewed catalogue; up to 3 focus areas with 3 exercises each; no AI, no timers |
| Daily limits | 5 generations and 15 chat messages per user per day, plus a project-wide guard |
| LibreOffice | Adopted, but optional: it converts `.ppt` files and draws imported slides as pictures |
| Slide design | 4 themes and 6 layouts for AI decks; imported decks keep their own design |

Decisions made with the owner during the build:

| Phase | Question | Decision |
| --- | --- | --- |
| 1 | Where do the database tests run? | On a throwaway Postgres cluster started by the tests, never on an existing database or the live project |
| 1 | Browser permissions | Tighter than the first draft: the browser can't create presentations and can change only their title and theme; job columns, slide images and word counts are server-only |
| 1 | Word budgets | The first and last slides get 0.7 of a normal slide's words (8 minutes: 93, 133 … 133, 93, exactly 1,120) |
| 7 | Imported slide text | Read-only: the preview is a picture of the original and export only writes notes, so edits to an imported title would show nowhere |
| 7 | Designed decks | Layout-aware text extraction with slide pictures sent to Gemini (section 4.6) |
| 8 | Focus areas from the profile | "Categories first, alerts as tie-breakers" (section 4.7) |
| 8 | End-to-end run | Both: a mocked browser run now, and a live run the owner starts once the migrations are applied |
| 8 | Prompt check | Build the harness; the owner runs it against the real API |

Standing instructions: no commits or pushes until asked; `.env` is never committed; the Supabase service role key and the Gemini key stay on the server; migrations are applied to the live project by the owner, not by me.

---

## 3. Architecture

```
Browser (React 18 + Vite)
  ├── Brief, script, chat, import, export, coaching ──► FastAPI /api/content/* ──► Gemini (google-genai)
  │                                                       ├── quota functions, job columns (service role)
  │                                                       └── LibreOffice: .ppt conversion, slide pictures
  ├── Outline and slide edits, reorder, ticks ──► Supabase database (RLS: own rows, allowed columns only)
  ├── File upload ──► Supabase Storage (private bucket, own folder only)
  └── Script progress ◄── Supabase Realtime, with polling as a backup
```

**Main design choices:**

1. **Every AI call goes through the backend.** The Gemini key never reaches the browser. Each call first reserves a slot in the daily limits in the database (one transaction with a lock, so two requests can't take the last slot), then calls Gemini, then records the result. Failures the user didn't cause (timeouts, server errors, bad output, Gemini's own 429) are refunded.
2. **Gemini's replies are checked twice.** The SDK is asked for JSON matching a schema, and the reply is validated again with Pydantic. A reply that doesn't fit gets one corrective retry that quotes the error back to Gemini.
3. **The script is written in the background.** `POST /script` returns at once; the job reports progress on the presentation row, which the page receives through Realtime. A stuck job is failed after 5 minutes and can be retried.
4. **Simple edits go straight to Supabase.** Outline titles, slide text, reordering and exercise ticks are direct writes, limited by row-level security and column grants. Anything that needs the AI, files or quota goes through the API.
5. **Exercises don't use the AI.** They come from a catalogue the team reviewed, so they cost no quota and every instruction was checked by a person.
6. **A demo mode.** `GEMINI_FAKE=1` plays back recorded replies, so the app can be shown when the free plan's limits are used up.

---

## 4. What was built

### 4.1 Foundations (phase 1)

- **Database:** presentations, slides, version history, chat messages, imports, AI usage, exercise catalogue, assigned exercises and focus areas, with RLS on every table (section 5).
- **Gemini gateway:** timeouts, one retry for timeouts and server errors, no retry on 429, safety blocks reported as `content_blocked`, an in-process per-minute limiter, and logs that hold ids and token counts but never prompts or replies.
- **Timing:** word counts, slide counts (about 1.1 slides a minute, 3 to 25), per-slide word budgets and time formatting, written once in Python and once in JavaScript and tested against the same shared cases.
- **Daily limits:** the window resets at midnight US Pacific time, following daylight saving (tested on both change days). `GET /api/content/usage` feeds the "1 of 5 left today" hints.
- **Catalogue:** 60 exercises, 6 for each of the 10 focus areas, with at least 4 for every skill level in every area.

### 4.2 Navigation (phase 2)

- New sidebar: Start practice, then Dashboard, Presentations, Exercises, Upload video, Reports.
- Inner pages show a back link and breadcrumb; top-level pages show none.
- The dashboard's quick actions are replaced by one **Next step** card: a script being written, a ready deck not yet practised, exercises left, or "create a presentation", in that order.

### 4.3 Presentations, brief and outline (phases 3 and 4)

- **Presentations (M2-1):** newest first, with search, live status badges and an empty state.
- **Brief (M2-2):** topic, one of five audiences or the user's own words, length, goal, tone, theme and optional points. The profile's skill level and feedback preferences are added to the prompt unless the user turns that off.
- **Outline (M2-3):** edit titles in place with autosave, drag or menu to reorder, remove slides, regenerate. "Write the script" saves pending edits first.
- **Script job:** one Gemini call for the whole deck, then layout rules (first slide title, last closing, limits on section and statement slides), then a length check: if the deck is more than 15% off its target, one corrective call rewrites only the slides more than 10% off, and is kept only if it brings the total closer. A notification says when the script is ready or failed.

### 4.4 Editor, slide design and export (phase 5)

- **Editor (M2-4):** a slide rail, the slide preview, title, bullets or layout fields, script with live timing, and talking points.
  - Autosave per field with a 1-second delay, sent at once when leaving a slide or the page.
  - Add, remove and reorder slides.
  - Version history with restore; a restore can itself be undone.
- **Themes and layouts (M2-7):** Indigo, Ocean, Sunrise and Graphite; title, section, points, two-column, statement and closing layouts.
  - One JSON recipe drives both the browser preview and the PowerPoint builder.
  - Text sizes are picked by the same fitting rule in Python and JavaScript.
  - Switching layout carries the content over and saves a revision first.
- **Export:**
  - AI decks are drawn in their theme on 16:9 slides, with the script in the speaker notes.
  - Imported decks download the user's own file with the script added to its notes.

### 4.5 AI chat (phase 6)

- A saved chat per slide, opened beside the slide on wide screens and as a drawer on smaller ones, with focus kept inside the drawer and Esc to close.
- Each reply proposes at most one change (title, bullets or a passage of the script), shown as before and after. **Apply** saves a revision first; **Discard** keeps the text.
- The proposed "before" text must appear exactly once in the slide. If the slide changed in the meantime, Apply returns `proposal_stale` instead of overwriting the user's edit.
- Selecting part of the script limits the change to that passage.
- **Refresh talking points** rewrites the points from the current script.

### 4.6 PowerPoint import (phase 7)

- **Upload:** the browser uploads to a private bucket under the user's own folder; the backend checks size, type, password protection, damage, slide count (60 at most), ZIP bombs and unsafe XML before reading anything.
- **Layout-aware extraction:** designed slides are read as blocks (cards, columns, headings with their text), with the title and the small "kicker" line above it found separately, and page numbers and footers ignored. The first version read card layouts row by row and lost the meaning of designed decks; this one was checked against a real 17-slide FYP deck.
- **Preview:** the summary shows each slide's title, kicker and blocks before the user commits.
- **Three script modes:** "Write it with AI" (with a talk length), "Use my speaker notes", or none for now.
- **Slide pictures:** with LibreOffice installed, `.ppt` files are converted and every slide is drawn as a picture for the editor and Module 3. For the AI script, pictures of the slides with the least text are sent along (low resolution, at most 20, within a token budget), and the request is retried without pictures if Gemini refuses it with a 429.
- **Imported decks in the editor:** the slide picture, the original text read-only under "From your file", and the file's speaker notes with "Use them as the script".

### 4.7 Coaching and exercises (phase 8)

- **Focus areas from the profile** (the rule agreed with the owner):
  1. Each selected feedback category gives areas in order of preference: pacing and pauses → steady pace, pausing; speech delivery → filler words, vocal variety; body language → gestures, posture, eye contact; content clarity → content structure; audience engagement → audience engagement.
  2. The first area of every selected category comes first, then the second areas, then the third, skipping repeats, until there are 3.
  3. An area whose real-time alert is on (pace, filler words, pauses) wins ties within a step, and fills any gap.
  4. The defaults fill to 3: steady pace, filler words, confident openings. A beginner with nothing set starts with confident openings.
- **Focus areas from analysed sessions:** as soon as Module 8 writes `analysis_results`, the latest session's scores are used instead. The lowest scores come first, an area scores 20 points lower when its metric is out of range (for example speaking rate outside 120 to 160 words a minute), and areas at 70 or more are skipped.
- **No reshuffling:** the inputs are hashed and stored with the areas, so visiting the page never changes them. They change only when the profile, skill level or analysed session changes. Exercises of an area that drops out are kept with their ticks and come back with it.
- **Exercises page (M2-6):** a checklist per area with progress for each area and overall.
  - A tick saves at once and survives a reload; if the save fails, it is undone with a message.
  - When an area is all done, **Get 3 more** assigns the next ones at the user's level; when there are none left, the page says so.
  - A note says whether the areas come from the profile or from analysed sessions.

---

## 5. Database changes

Eight new migrations in `supabase/migrations/`, applied in filename order:

| Migration | Adds |
| --- | --- |
| `20261204000000_module2_content.sql` | All Module 2 tables, triggers (word counts, slide totals, timing), RLS and column grants, the quota functions, `reorder_slides`, the slide layout check, the two storage buckets, Realtime on presentations, the 60-exercise catalogue, and the `content_ready` and `content_failed` notification kinds |
| `20261205000000_module2_outline.sql` | `create_ai_presentation`: a new deck and its outline slides in one step |
| `20261206000000_module2_script_job.sql` | The script job: start (with its quota reservation), progress, save, fail and the stuck-job sweep |
| `20261207000000_module2_editor.sql` | Version history: a revision before each change, at most 20 per slide, and `change_slide_layout` |
| `20261208000000_module2_refine.sql` | The chat: saving an exchange and applying a proposal in one transaction each |
| `20261209000000_module2_import.sql` | `commit_import` and `save_slide_images`; the browser can't add or delete slides on imported decks |
| `20261210000000_module2_import_images.sql` | `ai_usage.images_sent`, the number of slide pictures sent with an import script |
| `20261211000000_module2_coaching.sql` | `save_focus_areas` and `assign_more_exercises`, both with a per-user lock |

**Security rules, in short:**

- Users see and change only their own rows.
- The browser can change a presentation's title and theme, a slide's text fields, and an exercise's completion time, and nothing else.
- AI usage rows are invisible to the browser.
- Every function that reserves quota, writes job state or assigns exercises can be called only by the backend.
- The database tests check each of these rules (section 8).

---

## 6. Backend changes (FastAPI)

- **New routes** in `app/api/content_routes.py`, all under `/api/content` and all requiring a signed-in user:

  | Area | Routes |
  | --- | --- |
  | Limits | `GET /usage` |
  | Outline and script | `POST /presentations/outline`, `POST /presentations/{id}/outline/regenerate`, `POST /presentations/{id}/script` |
  | Editor and export | `POST /slides/{id}/revisions/{revision}/restore`, `GET /presentations/{id}/export.pptx`, `DELETE /presentations/{id}` |
  | Chat | `POST /slides/{id}/refine`, `POST /refine/{id}/apply`, `POST /refine/{id}/discard`, `POST /slides/{id}/points/refresh` |
  | Import | `POST /imports/analyze`, `POST /imports/{id}/commit`, `DELETE /imports/{id}`, `POST /presentations/{id}/images/retry` |
  | Coaching | `GET /coaching`, `POST /coaching/{area}/more` |

- **Errors** come back as `{detail, code}`, as in Module 1, with the codes in spec 5.3 (for example `ai_quota_exceeded` with `resets_at` and a `Retry-After` header, `proposal_stale`, `no_more_exercises`).
- **New services:**
  - `app/services/llm/`: the Gemini gateway, the demo-mode fake, and the prompts.
  - `app/services/content/`: timing, quota, outline, script job, chat, editor, slide design and fitting, PowerPoint export, extraction, import, the LibreOffice converter, and coaching.
- **Config:** Gemini models (`gemini-2.5-flash` for outlines and scripts, `gemini-3.5-flash-lite` for the chat), per-minute and daily limits, speaking rate (140 words a minute), import picture limits and the LibreOffice path. The version is now 0.3.0.
- **New packages:** `google-genai`, `python-pptx`, `pymupdf`, `python-multipart`, `tzdata` (Windows has no time-zone database of its own), and `psycopg` for the database tests.
- **Tests:** about 580 new, 621 in total (section 8).

---

## 7. Frontend changes (React)

| Area | Files |
| --- | --- |
| Pages | `PresentationsPage`, `NewPresentationPage`, `OutlinePage`, `EditorPage`, `ImportPage`, `ExercisesPage`; `DashboardPage` and `ComingSoonPage` updated |
| New components | `NextStepCard`, `PageMeta` (breadcrumbs), `ConfirmDialog`, `SignOutButton`, and in `components/content/`: slide preview and rail, layout and theme pickers, chat panel and proposal card, version history, import drop area and summary, script modes, job progress, save status, `FocusAreaChecklist` and more |
| Hooks | `usePresentations`, `usePresentation`, `useAutosave`, `useRefineChat`, `useUsage`, `useCoaching`, `useElementWidth` |
| Logic (with tests) | `timing`, `brief`, `autosave`, `slideLayouts`, `slideDesign`, `editorLayout`, `refine`, `importFile`, `presentationStatus`, `nextStep`, `exercises`, `errorMessages` |
| Styling | `styles/global.css`, extended for every Module 2 screen at all five sizes |
| Tooling | Added `@dnd-kit` (drag to reorder) and `@playwright/test` (browser checks, using the installed Microsoft Edge) |

---

## 8. Testing and verification

1. **Automated tests:** 627 backend and 182 frontend tests, all passing. The production build succeeds.
   - **Database tests** (`backend/tests/db`) start a throwaway Postgres cluster, apply all ten migrations and check the RLS and grant rules, the quota functions (including two connections racing for the last slot), the triggers, and every database function.
   - **Coaching tests** cover each profile rule, the repeats, the beginner default, the analysed-session path, the "no reshuffle" hash, the skill-level filter and both routes.
2. **Full journey in the browser, mocked backends** (`npm run check:flow`):
   - **Steps:** brief, outline edit, script job, editor, chat with Apply, export download, import with speaker notes, then exercises: tick, reload, finish an area, Get 3 more.
   - **Checked as well:** what each step sent (for example, ticks change only `completed_at`).
   - **Result:** 21 checks passed, with no page errors.
3. **Layout check** (`npm run check:layout`):
   - **Pages:** dashboard, presentations, brief, outline, editor, import and exercises.
   - **Sizes:** 1920, 1366, 820 and 390 px, and 200% zoom.
   - **Automatic checks:** sideways scrolling, controls cut off at the right edge, controls smaller than 24 × 24 px, and page errors.
   - **Result:** all 35 combinations pass. The editor's chat drawer and the import page have their own deeper checks (`check:editor-layout`, `check:import`), which also pass.
4. **Live checks done during the build:**
   - Chat and points calls against the real Gemini API, which found the retired chat model (section 9).
   - The import pipeline on a real 17-slide FYP deck: 11 slide pictures and about 8,000 input tokens for its AI script.
5. **Live journey** (`npm run check:live`, ready to run):
   - **Setup:** starts its own backend with `GEMINI_FAKE=1` and its own app, creates a temporary confirmed test user with the service key (kept in the Node process only), and runs the same steps against the real project.
   - **Cleanup:** deletes the user's files and the user afterwards, even when a step fails.
   - **Safety:** every step has a time limit with a clear message, long steps print progress every 10 s, a step fails at once when the page shows an error, and Ctrl+C still runs the cleanup. `--steps=presentation,import,exercises` runs only some parts.
   - **Result:** all 18 checks passed in two runs in a row on 5 December 2026. A read-only query afterwards found no `@example.com` users and no leftover profiles, presentations, `ai_usage` rows or stored files.
6. **Prompt check** (`python -m tests.prompt_eval`, ready to run):
   - **Briefs:** 10 fixed briefs covering 7 audiences (five fixed, two in the user's own words), 3 to 20 minutes, all four goals, and beginner, intermediate and advanced profiles.
   - **Method:** each brief goes through the app's own outline, script and length-fix code.
   - **Report:** a Markdown report with slide count, length within ±15%, and figures that aren't in the brief, plus hints for readability and transitions and a box for the reviewer.
   - **Status:** the harness has its own tests with recorded replies. It hasn't been run against the real API yet. It uses up to 30 requests on the main model, so it runs only when AI Studio shows room for that plus a margin of 30.

---

## 9. Problems found and fixed during the work

| Problem | Cause | Fix |
| --- | --- | --- |
| The chat model returned 404 | `gemini-2.5-flash-lite` is no longer offered to new API keys | The chat default is now `gemini-3.5-flash-lite`, checked with live calls |
| Two users could take the project's last AI slot | The quota lock was per user only | A project-wide lock as well; tested with two parallel connections |
| "Script ready" notifications were rejected | Module 1's check constraint didn't allow the new kinds | The migration extends it |
| Chat proposals failed for no visible reason | Gemini sometimes turns a line break into a space when quoting the script | A unique match after collapsing whitespace is accepted, using the script's exact text |
| LibreOffice hung on Windows | `soffice.exe` waits forever without a window, even for `--version` | The backend starts `soffice.com`, the console launcher, with a timeout and its own profile per run |
| Scripts for designed decks were poor | The first extraction read card layouts row by row and cut every slide to 5 bullets | Layout-aware extraction and slide pictures (section 4.6) |
| A big statistic ("≥ 99%") was taken as a slide title, and list items were joined with colons | Title and heading rules were too loose for real decks | Titles need at least 3 letters; a heading can't contain a colon; list items are joined with " · " |
| Imported scripts copied the speaker notes word for word and came out short | The prompt didn't say how to use the notes | The prompt says to use the notes for meaning, walk through the slide's blocks in order and fill the word budget |
| Edits to an imported slide's title showed nowhere | The preview is a picture and export only writes notes | Imported title and text are read-only, shown under "From your file"; the chat may change only the script |
| Imports would fail before the image-count migration is applied | Saving `images_sent` to a column that doesn't exist yet | The backend retries without it and logs a warning |
| The import page scrolled sideways on desktop | The hidden file input was 1,366 px wide: the general input width rule beat the screen-reader-only class | `.sr-only` now always wins; found by the new layout check |
| Daily limits failed on Windows | Windows Python has no time-zone database | `tzdata` added to the requirements |
| Demo mode failed for most talk lengths (found by the live journey) | The recorded outline has 9 slides; a 5-minute talk needs 6 ± 1, so the reply was rejected | Demo mode fits the recorded outline and script to the requested slide count |
| A renamed outline title sometimes snapped back | React loads the page twice in development, and the slower reply overwrote the typing | Only the newest load applies its reply |
| A ticked exercise sometimes showed as unticked | The same double load replaced the list after a tick | Only the newest load applies, and ticks made while it ran are kept |

---

## 10. Deviations from the SRS and mockups

| SRS item or mockup | Deviation | Reason |
| --- | --- | --- |
| FE-4 "PPT/PPTX" | `.ppt` is converted with LibreOffice; without LibreOffice only `.pptx` is accepted | `python-pptx` can't read the old binary format |
| FE-3 "improve content" | A chat per slide that proposes one change at a time | The user reviews every change; matches the approved mockups |
| FE-6 "generate exercises" | Chosen by rules from a reviewed catalogue, not written by the AI | No quota cost, consistent quality, no risk of wrong advice |
| FE-7 "suggest techniques" | Delivered as catalogue exercises with how-to instructions | Fewer screens, the outcome of the HCI review |
| FE-5 to FE-7 "analyse performance" | Focus areas come from the profile until Module 8 writes analysis results; the code for analysed sessions is ready and tested | Performance data doesn't exist yet |
| Spec 6.9 profile signals | Mapped to the real profile fields (feedback categories and alert switches); the planned keyword rules on a free-text goal were dropped | The profile has no free-text goal |
| M2-5 import | Imported slide text is read-only | Edits would appear in neither the preview nor the export |
| M2-6 exercises | A "Get 3 more" button and an "all done" message per area, and a link to the profile in the source note | FR2.6.5 and FR2.6.6; the mockup shows only the in-progress state |
| Module 1 navigation | Sidebar reduced to 5 links; dashboard quick actions replaced by the Next step card | Removes duplicate routes to the same features |

---

## 11. Supabase and setup status

| Step | Status |
| --- | --- |
| Migrations `20261204` to `20261208` (content, outline, script job, editor, chat) | Applied to the live project |
| Migrations `20261209` to `20261211` (import, image count, coaching) | Applied to the live project; functions and grants match the local files |
| Gemini key and model names in `.env` | Set; check the free-plan limits in AI Studio and adjust `GEMINI_RPM` and `PROJECT_DAILY_REQUESTS` if they changed |
| LibreOffice 7.6 or later on the backend machine | Optional; installed on the development machine |
| Exercise catalogue (60 texts) | To confirm: the team reviews the wording (spec 6.9) |
| Live journey, `npm run check:live` | Passed (section 8) |
| Prompt check, `python -m tests.prompt_eval` | To run when the free plan has room (up to 30 Gemini requests) |

Full instructions are in the README under **Setup**.

---

## 12. Known limitations and next steps

**Limitations**

- **Free plan:** the Gemini limits are small, shared by every user, and have been cut before. The project guard and demo mode soften this but can't remove it.
- **Chat scope:** one slide at a time; layout fields such as columns or the call to action are edited by hand.
- **Two tabs:** editing the same slide in two tabs, the last save wins.
- **Fonts:** without Inter installed, PowerPoint shows exported AI decks in Calibri, so line breaks can differ slightly from the preview.
- **Without LibreOffice:** imports accept only `.pptx` and show slides as text.
- **Focus areas:** profile-based until Module 8 provides analysis results.
- **Privacy:** on the free plan, Google may use prompts to improve its products; the brief page says so.

**Next steps**

1. Run `python -m tests.prompt_eval` from `backend/` when the free plan has room, then read the prompt report (spec 10.3 asks for no invented figures and lengths within ±15%).
2. Have the team review the 60 exercise texts.
3. Open a pull request from `module-2` into `main`.
4. Begin **Module 3**: live practice with the teleprompter, which reads the per-slide scripts, talking points and slide pictures built here.

**Housekeeping:** browser-check screenshots are written to `frontend/e2e/screenshots/` (ignored by git), and prompt reports to `backend/tests/prompt_eval/reports/`.
