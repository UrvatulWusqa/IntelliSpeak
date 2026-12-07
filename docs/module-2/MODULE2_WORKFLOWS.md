# Module 2 workflows, for the UML activity diagrams

This document describes how Module 2 (AI-Powered Coaching and Content Development) works, as it is
implemented in the code on the `module-2` branch. Every step, decision and error below comes from
the code; nothing is planned or assumed. File paths are relative to the repository root.

**Contents**

- Part A: actors, components and shared sub-activities (sign-in check, daily AI limit, Gemini call)
- Part B: the 13 functionalities, one section each
- Part C: material for drawing the activity diagram (swimlanes, nodes, fork/join, text flowchart)

---

# Part A. Actors, components and shared sub-activities

## A.1 Actors

| Actor | Kind | Role in Module 2 |
| --- | --- | --- |
| **Speaker** (signed-in user) | Primary human actor | Creates, edits, imports, exports and deletes presentations; chats with the AI; ticks exercises |
| **Google Gemini API** | External system | Writes outlines, scripts, chat replies and teleprompter points |
| **Supabase** | External system (platform) | PostgreSQL database with Row-Level Security (RLS), file Storage, Realtime change events, Auth tokens |
| **LibreOffice** | External program on the server | Converts old `.ppt` files and renders imported slides as PNG pictures (optional) |
| **System timer** | Time-based actor | Starts the background tasks: the stuck-job sweep every minute, and the upload clean-up every hour |

There is **no admin actor** in Module 2. The exercise catalogue is seeded by a migration, not
managed in the app.

## A.2 Swimlanes (components)

| Swimlane | What it contains |
| --- | --- |
| **User** | The Speaker's clicks and typing |
| **Frontend** | React app: pages in `frontend/src/pages`, hooks in `frontend/src/hooks`, helpers in `frontend/src/lib` |
| **Backend** | FastAPI: routes in `backend/app/api/content_routes.py`, services in `backend/app/services/content/`, AI in `backend/app/services/llm/` |
| **Database** | Supabase Postgres: tables, RLS, triggers and SQL functions in `supabase/migrations/20261204…` to `20261211…`; Storage buckets; Realtime |
| **External** | Google Gemini API; LibreOffice |

**Two paths to the database.** This matters for the diagram:

1. **Direct (Frontend → Database):** simple edits go straight from the browser to Supabase with the
   user's own token. RLS limits them to the user's rows and to allowed columns. Examples: renaming
   a slide, reordering, ticking an exercise, changing the theme.
2. **Through the backend (Frontend → Backend → Database):** anything that uses AI, files, quotas or
   several tables at once. The backend uses the service-role key and calls `security definer` SQL
   functions, so each of those steps runs as one transaction.

## A.3 Database tables used by Module 2

| Table / object | Purpose | Written by |
| --- | --- | --- |
| `presentations` | One row per deck: title, brief (topic, audience, duration, goal, tone, notes), `source` (`ai` or `import`), `status`, job progress, `theme`, `render_status`, `original_path`, `slide_count`, `est_seconds` | Backend functions; browser may update only `title` and `theme` |
| `presentation_slides` | One row per slide: `position`, `title`, `bullets`, `script`, `talking_points`, `points_stale`, `layout`, `layout_data`, `word_count`, `image_path`, `speaker_notes` | Browser (own rows, limited columns) and backend functions |
| `slide_revisions` | Version history: a snapshot per change, newest 20 kept per slide | SQL functions and trigger only |
| `refine_messages` | AI chat per slide: `role`, `content`, `selection`, `proposal`, `proposal_state` | Backend function; browser may read and delete own |
| `presentation_imports` | Each upload: `storage_path`, `status` (`analyzed`, `rejected`, `committed`, `abandoned`), `extracted` text | Backend only |
| `ai_usage` | One row per AI use: `kind`, `bucket`, `status`, `counted`, tokens, `gemini_requests`, `images_sent` | Backend only (no browser access) |
| `exercise_catalog` | 60 seeded exercises, 6 per focus area, with skill levels | Migration seed |
| `user_focus_areas` | The user's up to 3 ranked focus areas with `input_hash` | Backend function |
| `user_exercises` | Exercises assigned to the user, with `completed_at` | Backend function; browser may update only `completed_at` |
| `notifications` (Module 1 table) | `content_ready` / `content_failed` messages | Backend |
| `profiles` (Module 1 table) | Read for skill level, feedback categories and alert switches | Not written by Module 2 |
| Storage `presentation-uploads` | Uploaded and original `.pptx` files, under `{user_id}/…` | Browser uploads into own folder; backend moves and deletes |
| Storage `slide-images` | Rendered slide PNGs, under `{user_id}/{presentation_id}/{n}.png` | Backend |

**Automatic database triggers** (run on every slide write, whichever path made it):

- `slide_before_write`: recomputes `word_count` from `script`.
- `slides_after_change`: recomputes the presentation's `slide_count`, `est_seconds` (words ÷ 140 × 60)
  and `updated_at`.
- `set_updated_at`: keeps `updated_at` current on presentations and slides.
- `slide_revisions_keep_20`: deletes revisions beyond the newest 20 for that slide.

**Presentation status** (`presentations.status`), used by many decisions:

```
outline ──Write the script──▶ generating ──success──▶ ready
   ▲                              │
   └──── Try a different outline  └──failure / sweep──▶ failed ──Write the script again──▶ generating
needs_script ──Write the script with AI (imports)──▶ generating
```

**Render status** (`presentations.render_status`, imports only): `pending → rendering → done`, or
`→ failed` (Retry sets it back to `pending`), or `unavailable` when LibreOffice isn't installed.

## A.4 Shared sub-activity S1: authenticated API call

Used by **every** `/api/content/...` request.

1. Frontend `lib/api.js` (`apiGet`, `apiPost`, `apiDelete`, `apiDownload`) adds
   `Authorization: Bearer <Supabase access token>`.
2. Backend `SupabaseAuthMiddleware` (`backend/app/core/auth.py`) checks the token's signature, expiry,
   audience and issuer.
   - **Decision: token valid?** No → **401 "Not authenticated"** (end of request). Yes → continue.
3. The route runs. Errors come back as `{detail, code, ...}` (`backend/app/api/errors.py`, `AppError`).
   A request body that fails validation returns **422 `validation_error`** with a list of field errors.
4. Frontend maps `code` to a message (`frontend/src/lib/errorMessages.js`). If the server can't be
   reached at all: **"Could not reach the IntelliSpeak server. Check your connection and try again."**
   (`network_error`).

## A.5 Shared sub-activity S2: daily AI limit (reserve, call, settle)

Used by outline, regenerate, script, import with AI, chat message and points refresh.
Code: `backend/app/services/content/quota.py` (`reserve`, `run_ai`, `settle`) and the SQL function
`reserve_ai_quota` (`20261204000000_module2_content.sql`).

**Allowances per user per day** (the day runs midnight to midnight US Pacific time):

| Bucket | Used by | Limit |
| --- | --- | --- |
| `generation` | outline, regenerate, script, import AI script | 5 |
| `refine` | chat message, points refresh | 15 |

There is also a **project-wide limit** (`PROJECT_DAILY_REQUESTS`, default 200 Gemini requests a day).

**Flow:**

1. Backend calls `reserve_ai_quota(user, kind, bucket, user_limit, project_limit, window_start)`.
2. Database takes a project-wide lock (`pg_advisory_xact_lock`), so two requests can't both take the
   last slot.
3. Database counts the user's **counted** rows in this bucket since midnight Pacific.
   - **Decision: user's count ≥ limit?** Yes → raise `user_quota` → backend returns **429
     `ai_quota_exceeded`** ("You've used today's AI generations / refine messages. They reset at …")
     with `resets_at` and a `Retry-After` header. **End.**
4. Database sums `gemini_requests` for the whole project since midnight Pacific.
   - **Decision: project total ≥ project limit?** Yes → raise `project_quota` → **429 `ai_busy`**
     ("AI is busy today. Try again after the daily reset."). **End.**
5. Database inserts an `ai_usage` row (status `reserved`) and returns its id.
6. Backend calls Gemini (sub-activity S3).
7. **Decision: did the call (and the save that follows it) succeed?**
   - **Yes** → settle the row: `status = ok`, `counted = true`, tokens, latency, `gemini_requests`.
   - **No** → settle the row: `counted = false` (the use is **refunded**), status `error`, `busy` or
     `blocked`, plus the real number of Gemini requests (these still count against the project limit).
8. If the database is unreachable while reserving → **503 `service_unavailable`**. A failed settle is
   only logged; it never fails the user's request.

## A.6 Shared sub-activity S3: Gemini call

Code: `backend/app/services/llm/gemini_gateway.py` (`GeminiGateway.generate_json`). Demo mode
(`GEMINI_FAKE=1`) swaps in `FakeGateway` (`fake_gateway.py`), which plays back recorded replies and
fits them to the requested slide count.

1. **Decision: is there room in the per-minute limiter** (`GEMINI_RPM`, default 10)? It waits up to
   10 s; still no room → `ai_busy`.
2. Send the request with the JSON response schema (`backend/app/schemas/content.py`) and a timeout.
3. **Decision on the outcome:**

| Outcome | Action | Final error code (HTTP) |
| --- | --- | --- |
| Valid JSON that matches the schema | Return the parsed result | (success) |
| Timeout, network error or 5xx | Wait 2 s, retry once; if it fails again → | `ai_unavailable` (503) |
| Gemini says 429 | No retry | `ai_busy` (429) |
| Prompt blocked or finish reason SAFETY | No retry | `content_blocked` (422) |
| Invalid JSON, schema mismatch or MAX_TOKENS | One corrective retry quoting the error; if it fails again → | `ai_bad_output` (502) |
| No API key | — | `ai_unavailable` (503) |

Messages the user sees: "The AI didn't respond. Try again in a minute." / "AI is busy today…" /
"The AI couldn't help with this topic. Try rewording it." / "The AI gave an unusable answer. Try again."

---

# Part B. Functionalities

## F1. View the presentations library (mockup M2-1)

- **Trigger / start:** the Speaker opens **Presentations** in the sidebar (`/presentations`).
- **Actors:** Speaker, Supabase.
- **Main flow:**
  1. Frontend `PresentationsPage.jsx` → hook `usePresentations.js` reads `presentations` directly
     from Supabase, newest first (`order('updated_at', desc)`). RLS returns only the user's rows.
  2. Frontend subscribes to Realtime changes on the user's presentations.
  3. Each card shows a status badge (`lib/presentationStatus.js`: "Outline only", "Writing script…",
     "Script failed", "Needs a script", "Ready to practise") and "N slides · M min · AI generated /
     Imported".
  4. The Speaker types in **Search**; the list is filtered by title in the browser (`matchesSearch`).
  5. The Speaker opens a presentation.
- **Decision points:**
  - **Any presentations?** No → empty state with "create a presentation" and "import" actions.
  - **Search matches?** No → "No presentations match "…"."
  - **Where does a card open?** (`presentationPath`) Imported deck → editor. AI deck with status
    `outline`, `generating` or `failed` → outline page; `needs_script` or `ready` → editor.
- **Alternative flow:** a Realtime event (for example a job finishing) updates the badge without a reload.
- **Errors:** the read fails → error message with **Try again**.
- **Database:** SELECT `presentations` (RLS). Realtime subscription on `presentations`.
- **End:** the list is shown; or the chosen presentation opens on the outline page or in the editor.
- **Files:** `frontend/src/pages/PresentationsPage.jsx`, `frontend/src/hooks/usePresentations.js`,
  `frontend/src/lib/presentationStatus.js`.

## F2. Create an AI outline from a brief (mockup M2-2)

- **Trigger / start:** the Speaker clicks **New presentation** (`/presentations/new`).
- **Actors:** Speaker, Gemini, Supabase.
- **Main flow:**
  1. Frontend `NewPresentationPage.jsx` loads today's usage: `GET /api/content/usage` (`useUsage.js`).
     The backend runs `quota.get_usage`, which calls the SQL function `get_ai_usage`.
  2. The Speaker fills in the brief: topic, audience (5 fixed choices or "Other" with their own
     words), length in minutes, goal (inform, persuade, teach, pitch), and optionally tone, theme and
     "points you want included".
  3. The Speaker clicks **Create outline**.
  4. Frontend validates (`lib/brief.js`, `validateBrief`).
  5. Frontend sends `POST /api/content/presentations/outline` (sub-activity S1).
  6. Backend validates the body again (`OutlineRequest` in `schemas/content.py`).
  7. Backend `outline.create_outline` reads the Speaker's profile (`skill_level`, `presentation_goals`)
     for the prompt (`store.get_prompt_profile`).
  8. Backend works out the slide count: `min(25, max(3, round(1.1 × minutes)))` (`timing.slide_count`).
  9. Backend builds the prompt (`prompts.outline_prompt`) and runs S2 + S3 with kind `outline`,
     model `GEMINI_MODEL_MAIN`, and a schema that only accepts a count within ±1 of the target.
  10. Backend fits the count (`fit_slide_count`): one too many → drop the slide before the last;
      one too few → add "Questions and close".
  11. Backend saves through the SQL function `create_ai_presentation`, which in one transaction
      inserts the `presentations` row (status `outline`, source `ai`) and its slides
      (`insert_outline_slides`, 3 to 25 slides). Triggers set `slide_count` and `word_count`.
  12. Backend settles the AI use as counted (S2 step 7).
  13. Backend reads the slides back and returns **201** `{presentation_id, slides}`.
  14. Frontend navigates to `/presentations/{id}/outline` (F3).
- **Decision points:**
  - **Generations left = 0?** Yes → the **Create outline** button is disabled, with a usage hint. No → enabled.
  - **Brief valid in the browser?** No → field errors are shown (topic 5–200 characters; "Describe
    your audience in a few words."; "Choose a whole number from 2 to 30."; notes ≤ 1,000). The request
    is not sent. Yes → send.
  - **Body valid on the server?** No → 422 `validation_error` with field errors.
  - **Quota available?** (S2) No → 429 `ai_quota_exceeded` or `ai_busy`.
  - **Gemini succeeded?** (S3) No → error code; the use is refunded.
  - **Slide count within ±1 of the target?** No → corrective retry (S3); still wrong → `ai_bad_output`.
  - **Saved?** No → 503 `service_unavailable`; the use is refunded.
- **Errors:** every failure leaves the Speaker on the brief page with an error alert. Nothing is
  saved, and the generation is not used up.
- **Database:** RPC `get_ai_usage`; SELECT `profiles`; RPC `reserve_ai_quota` (INSERT `ai_usage`);
  RPC `create_ai_presentation` (INSERT `presentations`, `presentation_slides`); UPDATE `ai_usage`
  (settle); SELECT `presentation_slides`.
- **End:** a new presentation in status `outline`, and the outline page is open.
- **Files:** `frontend/src/pages/NewPresentationPage.jsx`, `frontend/src/lib/brief.js`,
  `frontend/src/hooks/useUsage.js`, `backend/app/api/content_routes.py` (`create_outline`, `usage`),
  `backend/app/services/content/outline.py` (`create_outline`, `_call`, `outline_schema`,
  `fit_slide_count`), `quota.py` (`run_ai`, `get_usage`), `timing.py` (`slide_count`),
  `backend/app/services/llm/prompts.py` (`outline_prompt`), migration `20261205000000_module2_outline.sql`.

## F3. Review and edit the outline (mockup M2-3)

- **Trigger / start:** the outline page opens (`/presentations/{id}/outline`), after F2 or from the library.
- **Actors:** Speaker, Supabase.
- **Main flow:**
  1. Frontend `OutlinePage.jsx` → `usePresentation.js` loads the presentation and its slides **in
     parallel** (`Promise.all`), and subscribes to Realtime updates on the presentation row.
  2. The Speaker edits in any order:
     - **Rename a slide:** the title changes on screen at once, and the autosaver
       (`lib/autosave.js`) saves it 1 s after typing stops: UPDATE `presentation_slides.title`.
     - **Reorder:** drag (`OutlineList.jsx`, dnd-kit) or the slide's menu → RPC `reorder_slides`.
     - **Remove a slide:** DELETE `presentation_slides`, then RPC `reorder_slides`.
     - **Add a slide:** INSERT `presentation_slides` ("New slide" at the end).
  3. The page shows "Saving…", "Saved" or an error.
  4. The Speaker continues with **Write the script** (F5) or **Try a different outline** (F4).
- **Decision points:**
  - **Page state?** Not found → "not found" page. Load error → "This outline could not be loaded. Try
    again". Loaded → continue.
  - **Does this deck belong on the outline page?** No (for example it's already `ready`) → redirect to
    the editor.
  - **Status `generating`?** Yes → show job progress (part of F5) instead of editing.
  - **Remove allowed?** Only while there are more than 3 slides. **Add allowed?** Only below 25.
  - **Did the autosave write fail?** Yes → retry after 2, 4 and 8 s; still failing → error status,
    and the value is kept for the next change or flush.
  - **Did a structure change fail?** Yes → undo it on screen, show "That change could not be saved, so
    the outline was reloaded. Try again." and reload from the server.
- **Database:** SELECT `presentations`, `presentation_slides`; UPDATE `presentation_slides` (title);
  RPC `reorder_slides` (checks the list matches the deck exactly, then sets every position in one
  statement); INSERT / DELETE `presentation_slides`. Triggers update `slide_count` and `updated_at`.
  All of these run under RLS.
- **End:** the outline is saved in the database (status still `outline`).
- **Files:** `frontend/src/pages/OutlinePage.jsx` (`rename`, `move`, `remove`, `add`, `structural`),
  `frontend/src/components/content/OutlineList.jsx`, `frontend/src/hooks/usePresentation.js`,
  `frontend/src/hooks/useAutosave.js`, `frontend/src/lib/autosave.js`, migration
  `20261204000000_module2_content.sql` (`reorder_slides`).

## F4. Try a different outline (regenerate)

- **Trigger / start:** on the outline page, the Speaker clicks **Try a different outline**.
- **Actors:** Speaker, Gemini, Supabase.
- **Main flow:**
  1. Frontend opens a confirmation dialog ("Try a different outline?").
  2. The Speaker confirms **Replace outline**.
  3. Frontend cancels pending title saves (every slide is about to be replaced).
  4. Frontend sends `POST /api/content/presentations/{id}/outline/regenerate`.
  5. Backend `outline.regenerate_outline` loads the presentation (`get_owned_presentation`).
  6. Backend checks the state **before** using any quota.
  7. Backend builds the brief from the stored row, reads the profile, and runs S2 + S3 (kind `outline`).
  8. Backend saves with the SQL function `replace_outline`, which checks the status again inside the
     transaction, deletes the old slides and inserts the new ones.
  9. Backend returns `{presentation_id, slides}`. Frontend closes the dialog, reloads the outline and
     refreshes the usage counter.
- **Decision points:**
  - **Confirmed?** No (Cancel) → nothing happens. Yes → continue.
  - **Presentation found and owned?** No → 404 `not_found`.
  - **Source `ai` and status `outline` or `failed`?** No → 409 `invalid_state` (no quota used).
  - **Quota and Gemini OK?** As in S2/S3.
  - **Still in a valid state when saving?** No → 409 `invalid_state`; the use is refunded.
- **Errors:** the dialog closes and an error alert shows; the old outline stays.
- **Database:** SELECT `presentations`, `profiles`; RPC `reserve_ai_quota`; RPC `replace_outline`
  (DELETE + INSERT `presentation_slides`); UPDATE `ai_usage`.
- **End:** the outline is replaced with a new one from the same brief.
- **Files:** `frontend/src/pages/OutlinePage.jsx` (`regenerate`), `backend/app/services/content/outline.py`
  (`regenerate_outline`, `get_owned_presentation`), migration `20261205000000_module2_outline.sql`.

## F5. Write the script (background job, progress and notification)

- **Trigger / start:**
  - AI deck: **Write the script** on the outline page.
  - Imported deck with status `needs_script`: **Write the script with AI** in the editor, with a
    confirmation dialog.
  - Imported deck committed with "Write it with AI": started automatically by F11.
- **Actors:** Speaker, Gemini, Supabase (database, Realtime), System timer (sweep).
- **Main flow, part 1 (request; synchronous):**
  1. Frontend flushes pending autosaves (`saver.flush()`).
  2. Frontend sends `POST /api/content/presentations/{id}/script`.
  3. Backend `script_job.start_script` loads the presentation (`get_owned_presentation`). The kind is
     `import_script` for imported decks, otherwise `script`.
  4. Backend calls the SQL function `start_script_job`. In one transaction it locks the presentation
     row, checks the status, reserves 1 generation (`reserve_ai_quota`), and sets status
     `generating`, `job_progress = 5` and `job_label = "Planning timing per slide"`.
  5. Backend schedules `run_script_job` as a FastAPI background task and returns **202**
     `{status: "generating"}`.
  6. Frontend shows the progress bar (`JobProgress.jsx`).
- **Main flow, part 2 (background job, `run_script_job`), which runs in parallel with part 3:**
  1. Load the presentation, its slides and the profile (`_load`). Calculate the target words
     (minutes × 140) and the budget per slide (`timing.slide_budgets`: first and last slides weighted 0.7).
  2. **AI deck:** UPDATE progress 30 "Writing scripts and talking points". Call Gemini once for the
     whole deck (kind `script`, `prompts.script_prompt`; the schema requires one slide per outline
     slide). Then fit layouts and limits (`fit_slides`): first slide `title`, last slide `closing`, at
     most 3 sections (only in decks of 10 or more), 1 statement per 5 slides, and every text cut to its
     limit.
     **Imported deck:** (`_write_import`)
     1. UPDATE progress 15 "Reading your slides".
     2. Wait up to 60 s for slide images (`_rendered_images`).
     3. Plan which images to send within the token budget (`import_inputs.plan_request`).
     4. UPDATE progress 30.
     5. Call Gemini (kind `import_script`) with every slide's text and the chosen images.
     6. If Gemini returns 429 while images were attached, retry once without images.
     7. Keep the original titles and bullets (`fit_import`).
  3. UPDATE progress 80 "Checking length against N minutes". Check the length (`off_budget`).
  4. Save with the SQL function `save_script`. In one transaction it checks the status is still
     `generating` and that the slide set hasn't changed, inserts a `generation` revision for every
     slide, updates the slides, keeps the newest 20 revisions, and sets status `ready` (progress 100).
  5. Settle the AI use as counted (one `ai_usage` row for the whole job).
  6. INSERT a notification `content_ready`: "Your script for … is ready. N slides, about M min.
     Open it to review and practise."
- **Main flow, part 3 (Frontend while the job runs):**
  1. Realtime pushes each update of the presentation row (progress and label). The page also polls
     every 5 s, and reloads when the tab becomes visible again, in case Realtime drops.
  2. When status changes to `ready`, the outline page redirects to the editor (or shows a "Script
     ready" panel if the tab was hidden). The notification bell shows the new notification.
- **Decision points:**
  - **Pending edits saved?** No → "Your latest changes aren't saved yet…"; the job is not started.
  - **Presentation found?** No → 404 `not_found`.
  - **Status `generating` already?** Yes → 409 `job_in_progress`.
  - **Status in (`outline`, `failed`, `needs_script`)?** No → 409 `invalid_state`.
  - **Quota available?** No → 429 `ai_quota_exceeded` / `ai_busy` (status stays as it was).
  - **AI deck or imported deck?** It decides the writing branch (step 2 of part 2).
  - **Imported: images ready within 60 s?** No → write from text only.
  - **Total words within ±15% of the target?** Yes → keep. No, and less than 150 s have passed → one
    length-fix call (kind `script_fix`) for the slides more than 10% off their budget. The fix is kept
    only if it brings the total closer; if the fix call fails, the first version stands.
  - **Whole AI part finished within 240 s?** No → fail with `ai_unavailable`.
  - **Slide set unchanged at save?** No → fail with `slides_changed`.
- **Error / exception flows** (all handled in `run_script_job`; the job never crashes):

| Exception | Result |
| --- | --- |
| Gemini error (`AIError`) | `_fail` with its code (`ai_unavailable`, `ai_busy`, `ai_bad_output`, `content_blocked`) |
| 240 s deadline | `_fail` with `ai_unavailable` |
| Slides changed during the job | `_fail` with `slides_changed`: "The outline changed while the script was being written. Try again." |
| Final strict check fails (`ValidationError`) | `_fail` with `ai_bad_output` |
| Database unreachable | `_fail` with `service_unavailable` |
| Presentation deleted or already swept (`StateConflict`) | Only refund the reservation; nothing to mark |
| Any other bug | `_fail` with `internal_error`: "Something went wrong on our side. Try again." |

  `_fail` does three things: it refunds the AI use (`counted = false`), calls the SQL function
  `fail_script_job` (status `failed`, `job_error`, `job_label` = the message), and inserts a
  `content_failed` notification: "Your script for … could not be written. … This didn't use one of
  your AI generations." The outline page then shows the error and **Write the script** again.
- **Alternative flow, stuck job (System timer):** `sweep_forever` runs at startup and every minute.
  `sweep_stuck_jobs` (SQL) finds presentations `generating` for over 5 minutes (for example, lost on a
  server restart), marks them `failed` ("Writing the script was interrupted. Try again."), refunds the
  use and sends `content_failed`. If the original job later tries to save, `save_script` refuses it.
- **Database:** SELECT `presentations`; RPC `start_script_job` (UPDATE `presentations`, INSERT
  `ai_usage`); SELECT `presentation_slides`, `profiles` (imports: also `presentation_imports.extracted`
  and slide images from Storage); UPDATE `presentations` (progress, several times); RPC `save_script`
  (INSERT `slide_revisions`, UPDATE `presentation_slides`, DELETE old revisions, UPDATE
  `presentations`); UPDATE `ai_usage`; INSERT `notifications`. On failure: RPC `fail_script_job`.
- **End:** status `ready` with scripts, talking points and layouts on every slide, plus a
  `content_ready` notification; **or** status `failed` with a message, a refund and a
  `content_failed` notification.
- **Files:** `frontend/src/pages/OutlinePage.jsx` (`writeScript`), `frontend/src/pages/EditorPage.jsx`
  (`writeScript`), `frontend/src/components/content/JobProgress.jsx`,
  `frontend/src/components/NotificationBell.jsx`, `backend/app/services/content/script_job.py`
  (`start_script`, `run_script_job`, `_load`, `_write`, `_write_import`, `_fix_length`, `fit_slides`,
  `off_budget`, `save_payload`, `_fail`, `sweep_stuck_jobs`, `sweep_forever`),
  `backend/app/services/content/import_inputs.py`, `prompts.py` (`script_prompt`, `fix_prompt`),
  `backend/app/main.py` (starts the sweep), migration `20261206000000_module2_script_job.sql`.

## F6. Edit the presentation in the editor (mockup M2-4)

- **Trigger / start:** the Speaker opens a `ready` or `needs_script` deck, or any imported deck
  (`/presentations/{id}?slide=N`).
- **Actors:** Speaker, Supabase.
- **Main flow:**
  1. Frontend `EditorPage.jsx` loads the presentation and slides in parallel (`usePresentation.js`)
     and subscribes to Realtime.
  2. The editor shows the slide rail, the slide preview (`SlidePreview.jsx`; AI decks are drawn from
     theme + layout, imported decks show the slide picture or a text preview), and the fields: title,
     bullets or layout fields, script with a live word count and time, and talking points.
  3. The Speaker does any of the following:
     - **Edit text** (title, bullets, script, layout fields, talking points): shown at once and
       autosaved 1 s after typing stops (UPDATE `presentation_slides`). Editing the script marks the
       talking points as out of date (`points_stale = true`).
     - **Switch slide:** pending edits are flushed first.
     - **Add / remove / reorder slides** (AI decks only): INSERT / DELETE `presentation_slides` and
       RPC `reorder_slides`, with confirmation for removing.
     - **Change layout** (AI decks): pending edits are flushed first, then RPC `change_slide_layout`,
       which saves a `layout_change` revision and then switches the layout.
     - **Change theme** (AI decks): UPDATE `presentations.theme` (indigo, ocean, sunrise, graphite).
     - **Version history:** the dialog (`RevisionDialog.jsx`) reads the newest 20 `slide_revisions`;
       **Restore** → `POST /api/content/slides/{id}/revisions/{revision_id}/restore` → SQL function
       `restore_slide_revision`, which first saves the current state as a new revision (so a restore
       can be undone), then writes the old snapshot back.
  4. The deck's total time updates from the word count.
- **Decision points:**
  - **Belongs in the editor?** No → redirect to the outline page.
  - **AI deck or imported?** Imported → the title and bullets are read-only (shown under "From your
    file"), slides can't be added or removed, and there are no layout or theme controls.
  - **Status `generating`?** Yes → the chat and export wait; job progress is shown.
  - **Talking points:** saved only when at least 3 are filled in.
  - **Remove:** only above 3 slides, and only after confirmation. **Add:** only below 25.
  - **Layout change: everything saved first?** No → "Your latest changes aren't saved yet…".
  - **Restore: version found and the deck not generating?** No → 404 `not_found` / 409.
- **Errors:**
  - A structure change fails → undo on screen, "That change could not be saved, so the slides were
    reloaded. Try again.", then reload.
  - A layout change fails → layout error message and reload.
  - The theme fails → theme reverted, "The theme could not be changed. Try again."
  - Autosave failure → retries, as in F3.
- **Database:** SELECT and UPDATE `presentation_slides` (RLS: the browser can't write `image_path`
  or `word_count`); RPC `reorder_slides`, `change_slide_layout`; UPDATE `presentations.theme`; SELECT
  `slide_revisions`; RPC `restore_slide_revision` (through the backend). Triggers keep `word_count`,
  `slide_count`, `est_seconds` and the 20-revision limit up to date.
- **End:** the edited deck is saved.
- **Files:** `frontend/src/pages/EditorPage.jsx` (`change`, `select`, `move`, `remove`, `add`,
  `changeLayout`, `changeTheme`, `restore`), `frontend/src/components/content/SlideRail.jsx`,
  `SlideFields.jsx`, `LayoutFields.jsx`, `TalkingPoints.jsx`, `RevisionDialog.jsx`, `SlidePreview.jsx`,
  `frontend/src/lib/slideDesign.js`, `backend/app/services/content/editor.py` (`restore_revision`),
  migration `20261207000000_module2_editor.sql`.

## F7. Refine a slide with the AI chat

- **Trigger / start:** in the editor, the Speaker clicks **Refine with AI**. Optionally they first
  select part of the script.
- **Actors:** Speaker, Gemini, Supabase.
- **Main flow, sending a message:**
  1. Frontend opens the chat panel or drawer (`RefinePanel.jsx`, `ChatDrawer.jsx`). `useRefineChat.js`
     loads this slide's saved chat directly from `refine_messages`.
  2. The Speaker types a message (1 to 500 characters) and clicks **Send**.
  3. Frontend flushes pending autosaves, so the AI sees the latest text.
  4. Frontend sends `POST /api/content/slides/{id}/refine` with `{message, selection?}`.
  5. Backend `refine.send_message` loads the slide and its presentation (`_owned_slide`).
  6. Backend checks the selection still matches the script (`resolve_selection`; it converts the
     browser's UTF-16 offsets).
  7. Backend reads every slide title (for the slides before and after) and the last 10 chat messages.
  8. Backend builds the prompt (`prompts.refine_prompt`), reserves 1 refine message (S2), and calls
     Gemini (S3) with kind `refine` and model `GEMINI_MODEL_CHAT`. The reply schema is
     `{reply, proposal?}`, where a proposal is `{field: title|bullets|script, before, after}`.
  9. Backend checks the proposal against the current slide (`_checked_reply`, `fit_proposal`).
  10. Backend saves both messages with the SQL function `save_refine_exchange` (the proposal starts as
      `pending`).
  11. Backend settles the use as counted and returns both messages. The chat shows the reply, and the
      proposal with **Apply** and **Discard**.
- **Main flow, Apply:** the Speaker clicks **Apply**.
  1. Frontend flushes autosaves.
  2. Frontend sends `POST /api/content/refine/{message_id}/apply`.
  3. The SQL function `apply_refine_proposal` checks the proposal against the current text.
  4. It saves an `ai_apply` revision.
  5. It writes the change (a script change marks the talking points stale) and sets the proposal to `applied`.
  6. Frontend updates the slide and shows "Change applied".
- **Main flow, Discard:** `POST /api/content/refine/{message_id}/discard` → `proposal_state = discarded`.
- **Main flow, Clear chat:** Frontend DELETEs this slide's `refine_messages` directly (RLS: own rows).
- **Decision points:**
  - **Refines left = 0?** Yes → Send disabled, with the reset time shown.
  - **Edits saved first?** No → "Your latest changes aren't saved yet…".
  - **Slide found?** No → 404 "We couldn't find that slide."
  - **Deck status `generating`?** Yes → 409 `job_in_progress`.
  - **Selection still matches?** No → 409 `proposal_stale` "The selected text has changed. Select it again."
  - **Quota / Gemini OK?** As in S2/S3; failures are refunded.
  - **Did the AI propose a change?** No → it is a reply only (for example a question). Yes → check it.
  - **Proposal usable?** Rules: `before` must be found exactly once in the script (allowing for
    whitespace differences); with a selection, only script text inside it may change; an imported
    slide allows script changes only; a title must stay one line under 150 characters; bullets must be
    1 to 5 lines under 90 characters; the script must stay under 4,000 characters; the change must
    differ from the current text.
    No → one corrective Gemini call. Still unusable, or that call fails → the reply is kept, the
    proposal dropped, and "I couldn't match that to your current text." added.
  - **Apply: proposal found / still pending / deck not generating / text unchanged since?** Not found
    → 404; not pending or generating → 409 `invalid_state` "This change was already applied or
    closed."; text changed → the proposal is marked `stale` → 409 `proposal_stale` "This part of the
    script has changed. Ask again."
  - **Discard: pending?** Not found → 404; not pending → 409 `invalid_state`.
- **Database:** SELECT `refine_messages`, `presentation_slides`, `presentations`; RPC
  `reserve_ai_quota`; RPC `save_refine_exchange` (INSERT 2 `refine_messages`); UPDATE `ai_usage`; RPC
  `apply_refine_proposal` (INSERT `slide_revisions`, UPDATE `presentation_slides`, UPDATE
  `refine_messages`); UPDATE `refine_messages` (discard); DELETE `refine_messages` (clear).
- **End:** the reply is shown and, if applied, the slide is changed with a revision saved for undo.
- **Files:** `frontend/src/pages/EditorPage.jsx` (`sendMessage`, `applyProposal`, `saveFirst`),
  `frontend/src/hooks/useRefineChat.js` (`load`, `send`, `apply`, `discard`, `clear`),
  `frontend/src/components/content/RefinePanel.jsx`, `ChatDrawer.jsx`, `frontend/src/lib/refine.js`,
  `backend/app/services/content/refine.py` (`send_message`, `_owned_slide`, `resolve_selection`,
  `_checked_reply`, `fit_proposal`, `apply_proposal`, `discard_proposal`), `prompts.py`
  (`refine_prompt`, `refine_fix_message`), migration `20261208000000_module2_refine.sql`.

## F8. Refresh the teleprompter points

- **Trigger / start:** in the editor, the Speaker clicks the refresh button on the talking points.
  It is shown only when the points are out of date after a script edit, or when the slide has no
  points yet (`TalkingPoints.jsx`).
- **Actors:** Speaker, Gemini, Supabase.
- **Main flow:**
  1. Frontend flushes autosaves.
  2. Frontend sends `POST /api/content/slides/{id}/points/refresh`.
  3. Backend `refine.refresh_points` loads the slide (`_owned_slide`).
  4. Backend runs S2 + S3 with kind `points` (refine bucket, chat model, schema of 3 to 5 points).
  5. Backend cuts each point to 60 characters.
  6. Backend saves with the SQL function `save_points`, which keeps the old points as a revision.
  7. Backend returns `{talking_points, points_stale, revision_id}`. Frontend shows "Teleprompter
     points refreshed".
- **Decision points:**
  - **Is the script empty?** Yes → 409 "Write a script for this slide first."
  - **Deck generating?** Yes → 409 `job_in_progress`.
  - **Fewer than 3 usable points?** Yes → 502 `ai_bad_output`; refunded.
  - **Script changed while the call ran?** Yes → `save_points` still saves the new points but sets
    `points_stale = true` (they were made from the older script). No → `points_stale = false`.
  - **Slide deleted, or the deck started generating, meanwhile?** Yes → 404 `not_found` / 409
    `invalid_state` from `save_points`; the use is refunded.
- **Database:** SELECT `presentation_slides`, `presentations`; RPC `reserve_ai_quota`; RPC
  `save_points` (INSERT `slide_revisions`, UPDATE `presentation_slides`); UPDATE `ai_usage`.
- **End:** the slide has fresh talking points.
- **Files:** `frontend/src/pages/EditorPage.jsx` (`refreshPoints`),
  `frontend/src/components/content/TalkingPoints.jsx`, `backend/app/services/content/refine.py`
  (`refresh_points`), `prompts.py` (`points_prompt`), migration `20261208000000_module2_refine.sql`.

## F9. Export to PowerPoint

- **Trigger / start:** the Speaker clicks **Export .pptx** in the editor header, or in the "⋯" menu
  when the header is narrow.
- **Actors:** Speaker, Supabase.
- **Main flow:**
  1. Frontend flushes autosaves.
  2. Frontend calls `apiDownload('/api/content/presentations/{id}/export.pptx')`.
  3. Backend `editor.export_pptx` loads the presentation and reads every slide (`export_slides`).
  4. **AI deck:** `build_ai_deck` draws themed slides with the layouts (`pptx_export.py`, using
     `slide_design.py`), with the scripts in the speaker notes.
     **Imported deck:** downloads the original file from Storage, and `build_import_deck` writes the
     scripts into its speaker notes.
  5. Backend returns the file (`Content-Disposition: attachment; filename="<title>.pptx"`). The
     browser downloads it.
- **Decision points:**
  - **Deck generating?** Yes → 409 `job_in_progress`.
  - **AI or imported?** It decides the build branch.
  - **Imported: is the original file present?** No → 409 "The original file of this presentation is missing."
- **Errors:** 404 `not_found`; 503 `service_unavailable`. The error shows in the editor.
- **Database:** SELECT `presentations`, `presentation_slides`; Storage download from
  `presentation-uploads` (imports).
- **End:** a `.pptx` file is downloaded.
- **Files:** `frontend/src/pages/EditorPage.jsx` (`exportDeck`), `frontend/src/lib/api.js`
  (`apiDownload`), `backend/app/services/content/editor.py` (`export_pptx`),
  `backend/app/services/content/pptx_export.py` (`build_ai_deck`, `build_import_deck`, `filename`),
  `backend/app/services/content/slide_design.py`, `slide_fit.py`.

## F10. Delete a presentation

- **Trigger / start:** in the editor's "⋯" menu, the Speaker chooses **Delete**.
- **Actors:** Speaker, Supabase.
- **Main flow:**
  1. Frontend asks for confirmation ("Delete this presentation?").
  2. Frontend cancels pending autosaves.
  3. Frontend sends `DELETE /api/content/presentations/{id}`.
  4. Backend `editor.delete_presentation` loads the presentation and its slides.
  5. Backend deletes the original upload (if any) from `presentation-uploads`.
  6. Backend deletes all slide images from `slide-images`.
  7. Backend deletes the presentation row. The database cascades to slides, revisions and chat
     messages; `sessions.presentation_id` is set to null.
  8. Backend returns 204. Frontend shows "Presentation deleted" and goes to `/presentations`.
- **Decision points:**
  - **Confirmed?** No → nothing happens.
  - **Found and owned?** No → 404.
  - **Files removed?** No → 503, and the row is kept, so the Speaker can retry with nothing left
    behind unreachable.
- **Database:** SELECT `presentations`, `presentation_slides`; Storage DELETE (two buckets); DELETE
  `presentations` (cascade).
- **End:** the presentation and all its data and files are gone.
- **Files:** `frontend/src/pages/EditorPage.jsx` (`deleteDeck`), `backend/app/services/content/editor.py`
  (`delete_presentation`).

## F11. Import a PowerPoint file (mockup M2-5)

- **Trigger / start:** the Speaker clicks **Import** (`/presentations/import`).
- **Actors:** Speaker, Supabase (Storage and database), LibreOffice, Gemini (only with the AI script
  option), System timer (clean-up).
- **Main flow, part 1: choose and upload:**
  1. Frontend `ImportPage.jsx` shows the drop zone (`ImportDropzone.jsx`). The Speaker drops or
     chooses a `.pptx` or `.ppt` file.
  2. Frontend checks the file (`lib/importFile.js`, `fileProblem`): extension, at most 25 MB, not empty.
  3. Frontend uploads it directly to Storage: `presentation-uploads/{user_id}/{random uuid}.pptx`.
- **Main flow, part 2: analyze** (`POST /api/content/imports/analyze` →
  `importer.analyze`). The checks run in this order:
  1. The path must be exactly `{user_id}/{file}.pptx|.ppt` (`upload_path_ok`); otherwise 404.
  2. Download the file from Storage; if it's missing, 404 "We couldn't find that upload. Choose the
     file again."
  3. Size at most 25 MB (`file_too_large`, 413).
  4. Magic bytes (`sniff`):
     - not ZIP and not OLE → `file_type_invalid` (415);
     - an OLE file named `.pptx` → `file_encrypted` (422);
     - an OLE `.ppt` → if LibreOffice is available, convert it to `.pptx` (`conversion_failed` (422)
       if that fails); otherwise `legacy_ppt` (415).
  5. ZIP safety (`check_zip`: number of entries, total size, compression ratio, required parts) →
     `file_corrupt` (422).
  6. python-pptx can open it → otherwise `file_corrupt`.
  7. At most 60 slides → otherwise `too_many_slides` (422).
  8. Extract the text in reading order (`extract`: title, kicker, text blocks, notes) → no text at all
     → `no_text_found` (422).
  9. **Success:** a converted file is saved as `.pptx` and the `.ppt` deleted. INSERT
     `presentation_imports` (status `analyzed`, `extracted`, `slide_count`, `notes_count`). Return
     `{import_id, slide_count, notes_count, converted, preview}`.
  10. **Rejection (checks 3 to 8):** INSERT `presentation_imports` (status `rejected`, `error_code`),
      delete the uploaded file, and return the error code.
- **Main flow, part 3: summary and choice:**
  1. Frontend shows the summary (`ImportSummary.jsx`): "N slides · speaker notes on M of them" and a
     preview of the text found.
  2. The Speaker picks a script mode (`ScriptModeOptions.jsx`): **Write it with AI** (uses 1
     generation; the Speaker also picks a length from 2 to 30 minutes), **Use my speaker notes**, or
     **No script yet**.
  3. The Speaker clicks **Import**, or **Replace** to choose another file.
- **Main flow, part 4: commit** (`POST /api/content/imports/{id}/commit` → `importer.commit`):
  1. Load the import row; it must be `analyzed`.
  2. Build the slides (`slides_payload`: title, the first 5 text blocks as bullets, notes).
  3. Create a presentation id. `render_status` = `pending` if LibreOffice is available, otherwise
     `unavailable`.
  4. Copy the upload to `{user_id}/{presentation_id}/original.pptx`.
  5. SQL function `commit_import`, in one transaction:
     1. lock the import row and check its status;
     2. **if mode = ai**, reserve 1 generation (`reserve_ai_quota`, kind `import_script`);
     3. insert the presentation (source `import`, status: `generating` for ai; `ready` for notes when
        any slide has notes; otherwise `needs_script`);
     4. insert the slides (the script = the notes for mode notes, otherwise empty);
     5. mark the import `committed`.
  6. Delete the original upload path.
  7. Schedule `after_commit` in the background, and return **201** `{presentation_id, status, render_status}`.
  8. Frontend navigates to the editor (F6).
- **Main flow, part 5: background work (`after_commit`). FORK: these two run in parallel**
  (`asyncio.gather`):
  - **Branch A (mode ai only): the script job** `run_script_job` (F5, imported branch). It waits up to
    60 s for branch B's images.
  - **Branch B (LibreOffice available only): slide images** `render_images`:
    1. set `render_status` pending → rendering;
    2. download the original;
    3. skip hidden slides;
    4. LibreOffice renders each slide to a PNG;
    5. check the page count matches the visible slides and each image is at most 5 MB;
    6. upload each PNG to `slide-images/{user}/{presentation}/{n}.png`;
    7. the SQL function `save_slide_images` stores the paths and sets `render_status = done`.
  - **JOIN:** the background task ends when both branches have finished.
  - Meanwhile the editor shows the script progress and the render status (`RenderStatus.jsx`) through
    Realtime and 5 s polling. When images are done, only `image_path` is merged into the slides on screen.
- **Main flow, Replace** (`DELETE /api/content/imports/{id}` → `importer.discard`): deletes the
  uploaded file and marks the row `abandoned`. The Speaker chooses a new file.
- **Main flow, Retry images** (`POST /api/content/presentations/{id}/images/retry`): only when
  `render_status = failed`. It sets `pending` and starts `render_images` again in the background.
- **Decision points:**
  - **File passes the browser checks?** No → error message ("Choose a .pptx file." / "This file is
    over 25 MB." / "This file seems damaged…"); nothing is uploaded.
  - **Upload succeeded?** No → `file_too_large` (Storage 413) or "The file didn't finish uploading…".
  - **Each analyze check** (above): fail → rejected, with its message.
  - **Old `.ppt`?** Yes → LibreOffice installed? Yes → convert; No → `legacy_ppt`.
  - **Generations left?** The default mode is AI unless none are left; then notes if there are any, otherwise none.
  - **Import row `analyzed`?** No → 409 `invalid_state`; missing → 404.
  - **Upload still there to copy?** No → 409 "The uploaded file is no longer there. Choose the file again."
  - **Mode = ai: quota available?** No → 429; the copied original is deleted again.
  - **Which status?** ai → `generating`; notes with notes → `ready`; otherwise `needs_script`.
  - **LibreOffice available?** Yes → render images; No → `unavailable` (text previews only).
  - **Rendering: page count matches and images ≤ 5 MB?** No → `failed` (offers **Retry**); uploaded
    images are deleted.
  - **Deck deleted while rendering?** Yes → `save_slide_images` returns false and the images are removed.
  - **Retry: render failed and LibreOffice available?** No → 409 `invalid_state`.
  - **Replace: import already committed?** Yes → 409; already abandoned → OK (no-op).
- **Alternative flow, clean-up (System timer):** `housekeeping_forever` at startup marks renders cut
  short by a restart as `failed`. Then, every hour, `clean_up_imports` deletes uploads still
  `analyzed` or `rejected` after 24 hours and marks them `abandoned`.
- **Database:** Storage upload, download, copy and delete (`presentation-uploads`, `slide-images`);
  INSERT `presentation_imports`; RPC `commit_import` (INSERT `presentations`, `presentation_slides`,
  `ai_usage`; UPDATE `presentation_imports`); UPDATE `presentations.render_status`; RPC
  `save_slide_images` (UPDATE `presentation_slides.image_path`, `presentations`); plus the script job
  tables of F5.
- **End:** an imported presentation open in the editor, with:
  - a script from the AI, the notes, or none;
  - slide pictures (`done`), or text previews with Retry (`failed`), or text only (`unavailable`).
- **Files:** `frontend/src/pages/ImportPage.jsx` (`read`, `replace`, `commit`),
  `frontend/src/lib/importFile.js`, `frontend/src/components/content/ImportDropzone.jsx`,
  `ImportSummary.jsx`, `ScriptModeOptions.jsx`, `RenderStatus.jsx`,
  `backend/app/services/content/importer.py` (`analyze`, `_reject`, `commit`, `after_commit`,
  `discard`, `render_images`, `retry_images`, `clean_up_imports`, `housekeeping_forever`),
  `pptx_extractor.py` (`sniff`, `check_zip`, `open_deck`, `extract`), `converter.py`
  (`ppt_to_pptx`, `render_slides`), `import_inputs.py`, migrations
  `20261209000000_module2_import.sql` and `20261210000000_module2_import_images.sql`.

## F12. Focus areas and exercises (mockup M2-6)

- **Trigger / start:** the Speaker opens **Exercises** (`/exercises`).
- **Actors:** Speaker, Supabase. No AI is used and no quota is spent.
- **Main flow, load:**
  1. Frontend `ExercisesPage.jsx` → `useCoaching.js` sends `GET /api/content/coaching`.
  2. Backend `coaching.get_coaching` reads the profile (skill level, feedback categories, alert
     switches) and the latest analysis results (`latest_analysis`).
  3. Backend ranks up to 3 focus areas (`_ranking`):
     - **From analysis** (when a session has been analysed): the lowest scores first. An area's score
       drops by 20 when its metric is out of range (for example words per minute outside 120–160).
       Areas scoring 70 or more are skipped, and the defaults fill up to 3.
     - **From the profile** (otherwise): each selected category's areas in order of preference, areas
       with their alert switch on first, then the remaining alert areas, then the defaults. A beginner
       with nothing selected gets "Confident openings" first.
  4. Backend computes a hash of the inputs and compares it with the stored `user_focus_areas.input_hash`.
  5. If it changed, the SQL function `save_focus_areas` replaces the focus areas and assigns 3
     exercises (at the user's skill level) to each area that has none yet.
  6. Backend builds each area: its assigned exercises (title, instructions, category, completed) and
     whether more are available. It returns `{source, focus_areas}`.
  7. Frontend shows up to 3 areas with checklists (`FocusAreaChecklist.jsx`) and "N of 9 done".
- **Main flow, tick an exercise:**
  1. The Speaker ticks or unticks a box.
  2. Frontend updates the screen at once.
  3. Frontend sends an UPDATE of `user_exercises.completed_at` directly to Supabase (RLS: own rows,
     only that column), asking for the row back.
  4. If the save fails, or no row comes back, the tick is rolled back with the toast "Your tick wasn't
     saved. Check your connection and try again."
- **Main flow, Get 3 more:**
  1. Once every exercise in an area is done, the Speaker clicks **Get 3 more**.
  2. Frontend sends `POST /api/content/coaching/{area}/more`.
  3. The SQL function `assign_more_exercises` takes a per-user lock and adds up to 3 unassigned
     catalogue exercises at the user's level.
  4. Frontend replaces the area and shows "N new exercises added."
- **Decision points:**
  - **Has a session been analysed?** Yes → rank from analysis; No → rank from the profile.
  - **Inputs changed since the last visit (hash differs)?** Yes → save the new ranking and assign
    exercises; No → keep the stored areas (visiting never reshuffles).
  - **Area already has exercises?** No → assign 3; Yes → keep them.
  - **Tick saved?** No → roll back.
  - **Get 3 more: valid area?** No → 404 "That isn't one of your focus areas." **All done in the
    area?** No → 409 "Finish this area's exercises first." **Any left at this level?** No → 409
    `no_more_exercises` "You've done every exercise for this area at your level. Nice work." The page
    then reloads.
- **Errors:** database unreachable → 503 "IntelliSpeak can't reach its database right now…".
- **Database:** SELECT `profiles`, `analysis_results`, `user_focus_areas`, `user_exercises`,
  `exercise_catalog`; RPC `save_focus_areas` (DELETE + INSERT `user_focus_areas`, INSERT
  `user_exercises`); UPDATE `user_exercises.completed_at` (browser); RPC `assign_more_exercises`
  (INSERT `user_exercises`).
- **End:** the Speaker sees their focus areas and exercises, and their ticks are saved.
- **Files:** `frontend/src/pages/ExercisesPage.jsx`, `frontend/src/hooks/useCoaching.js` (`load`,
  `toggle`, `getMore`), `frontend/src/components/content/FocusAreaChecklist.jsx`,
  `frontend/src/lib/exercises.js`, `backend/app/services/content/coaching.py` (`get_coaching`,
  `_ranking`, `areas_from_profile`, `areas_from_snapshot`, `input_hash`, `assign_more`), migration
  `20261211000000_module2_coaching.sql`.

## F13. Dashboard "Next step" card

- **Trigger / start:** the Speaker opens the **Dashboard**.
- **Actors:** Speaker, Supabase.
- **Main flow:**
  1. Frontend `NextStepCard.jsx` reads three things **in parallel** (`Promise.all`): the newest 100
     presentations, the user's exercises, and their focus areas. It also subscribes to Realtime on presentations.
  2. `pickNextStep` (`lib/nextStep.js`) chooses one card.
- **Decision points (checked in this order; the first match wins):**
  1. **Is a script being written?** → "generating" card with its progress.
  2. **Is a deck `ready` that hasn't been practised yet** (no session linked to it)? → "practise" card.
  3. **Does a current focus area have unticked exercises?** → "exercises" card with how many are left.
  4. **Otherwise** → "create a presentation" card.
  - A practice cooldown from Module 1 is active → the practise button is disabled, showing
    "Available in hh:mm".
- **Errors:** a read fails → "We couldn't load your next step".
- **Database:** SELECT `presentations`, `user_exercises`, `user_focus_areas` (RLS); Realtime.
- **End:** one next-step card is shown.
- **Files:** `frontend/src/components/NextStepCard.jsx`, `frontend/src/lib/nextStep.js`.

---

# Part C. Material for the activity diagram

## C.1 Start and end nodes

| Workflow | Start node | End nodes |
| --- | --- | --- |
| Whole Module 2 (consolidated) | Speaker opens IntelliSpeak while signed in | (1) Deck ready to practise; (2) Deck exported; (3) Deck deleted; (4) Exercises updated; (5) Flow ended on an error the Speaker can retry |
| F2 Create outline | Click **New presentation** | Outline page open / error on the brief page |
| F5 Script job | Click **Write the script** | Status `ready` + notification / status `failed` + notification + refund |
| F7 AI chat | Click **Send** | Reply shown (with or without a proposal) / error |
| F11 Import | Choose a file | Imported deck in the editor / rejection message |
| F12 Exercises | Open **Exercises** | Areas shown; tick saved / rolled back |
| Background sweep | System timer, every minute | Stuck jobs marked failed |
| Background clean-up | System timer, every hour | Old uploads deleted |

## C.2 All activities in execution order (consolidated)

1. Speaker opens IntelliSpeak (signed in; Module 1).
2. Frontend shows the Dashboard, with the Next step card (F13).
3. Speaker chooses: **New presentation** (→ 4), **Import** (→ 20), **Presentations** (→ 34) or **Exercises** (→ 36).
4. Frontend loads AI usage (`GET /usage`).
5. Speaker fills in the brief and clicks **Create outline**.
6. Frontend validates the brief.
7. Backend validates, checks the token, and reads the profile.
8. Database reserves a generation (`reserve_ai_quota`).
9. Gemini writes the outline.
10. Backend fits the slide count and saves (`create_ai_presentation`); settles usage.
11. Frontend shows the outline; Speaker renames, reorders, adds or removes slides (autosave, directly to the Database).
12. Speaker either regenerates (→ 8, through the regenerate endpoint) or clicks **Write the script**.
13. Frontend flushes autosaves; Backend `start_script_job` (lock, status check, reserve, status `generating`); 202.
14. **FORK:** Backend background job (15–18) ‖ Frontend progress display (19).
15. Job: load data, calculate budgets; progress 30.
16. Gemini writes every slide's script and points; Backend fits layouts and limits.
17. Progress 80; length check; optional length-fix call to Gemini.
18. Database `save_script` (revisions, slides, status `ready`); settle usage; insert notification.
    On any failure: refund, `fail_script_job`, `content_failed` notification.
19. Frontend shows progress (Realtime + 5 s polling) until the status changes. **JOIN.**
20. (Import) Speaker chooses a file; Frontend checks it and uploads it to Storage.
21. Backend analyzes it: path, download, size, type, (convert .ppt), ZIP safety, open, slide count, extract text.
22. Database saves the import (`analyzed`), or it is rejected and the file deleted.
23. Frontend shows the summary; Speaker picks a script mode (and length for AI), or **Replace** (→ 20).
24. Backend copies the original and calls `commit_import` (reserve if AI; insert presentation and slides).
25. Frontend opens the editor.
26. **FORK (background):** script job (as 15–18, import branch) ‖ render slide images (27–28).
27. LibreOffice renders the PNGs; Backend uploads them.
28. Database `save_slide_images` (`done`), or `failed` → Retry possible. **JOIN.**
29. Editor: Speaker edits text (autosave), slides, layout, theme; restores versions.
30. Speaker opens the AI chat and sends a message → reserve refine → Gemini → check proposal → save both messages.
31. Speaker clicks **Apply** (revision + change) or **Discard**.
32. Speaker refreshes the talking points → reserve refine → Gemini → `save_points`.
33. Speaker exports (`.pptx` downloaded) or deletes (files, then the row).
34. (Presentations) Frontend lists the decks; Speaker searches and opens one (→ 11 or 29).
35. Deck is ready to practise (end).
36. (Exercises) Backend ranks the focus areas (profile or analysis); assigns exercises if the inputs changed.
37. Speaker ticks exercises (directly to the Database), and clicks **Get 3 more** when an area is done.
38. Exercises are updated (end).

## C.3 Decision nodes

| # | Decision (diamond) | Branches |
| --- | --- | --- |
| D1 | Access token valid? | No → 401 end; Yes → continue |
| D2 | Which action? (dashboard / sidebar) | New presentation / Import / Presentations / Exercises |
| D3 | Generations left > 0? | No → Create/Write buttons disabled; Yes → enabled |
| D4 | Brief valid (browser)? | No → show field errors, back to the form; Yes → send |
| D5 | Body valid (server)? | No → 422; Yes → continue |
| D6 | User's daily limit reached? | Yes → 429 `ai_quota_exceeded`; No → D7 |
| D7 | Project daily limit reached? | Yes → 429 `ai_busy`; No → reserve |
| D8 | Gemini outcome? | OK → continue; timeout/5xx → retry once; bad JSON → corrective retry; 429 → `ai_busy`; blocked → `content_blocked` |
| D9 | Outline slide count within ±1? | No → corrective retry; Yes → fit the count |
| D10 | Saved to the database? | No → 503 + refund; Yes → settle as counted |
| D11 | Structure change saved? | No → undo + reload; Yes → keep |
| D12 | Regenerate confirmed, and status outline/failed? | No → stop / 409; Yes → regenerate |
| D13 | Pending edits saved? | No → "not saved yet" message; Yes → continue |
| D14 | Presentation status for the script job? | generating → 409 `job_in_progress`; other than outline/failed/needs_script → 409 `invalid_state`; OK → start |
| D15 | AI deck or imported deck? | AI → whole-deck script; Imported → wait for images, then the import script |
| D16 | Images ready within 60 s? | No → text only; Yes → attach the chosen images |
| D17 | Gemini 429 with images attached? | Yes → retry without images; No → fail |
| D18 | Total words within ±15%? | Yes → save; No → D19 |
| D19 | Less than 150 s used? | Yes → length-fix call (kept only if closer); No → save as is |
| D20 | Finished within 240 s, and slides unchanged? | No → fail (refund + notification); Yes → `save_script` |
| D21 | Job stuck > 5 min? (sweep) | Yes → mark failed + refund + notify; No → nothing |
| D22 | File passes the browser checks? | No → error message; Yes → upload |
| D23 | Each analyze check passes? (path, size, type, encrypted, ZIP, parse, ≤ 60 slides, text found) | No → rejected + file deleted; Yes → analyzed |
| D24 | Old .ppt, and is LibreOffice available? | Yes/Yes → convert; Yes/No → `legacy_ppt` |
| D25 | Script mode? | ai → reserve + status generating; notes with notes → ready; otherwise → needs_script |
| D26 | LibreOffice available? | Yes → render images in parallel; No → `unavailable` |
| D27 | Render OK (page count, ≤ 5 MB)? | No → `failed` (Retry); Yes → `done` |
| D28 | Imported deck? (editor) | Yes → title/bullets read-only, fixed slides; No → full editing |
| D29 | Refines left > 0? | No → Send disabled; Yes → send |
| D30 | Selection still matches? | No → 409 `proposal_stale`; Yes → continue |
| D31 | AI proposed a change? | No → reply only; Yes → D32 |
| D32 | Proposal matches the current text? | Yes → save as pending; No → corrective call → still no → drop it + "I couldn't match…" |
| D33 | Apply: still pending and text unchanged? | Yes → revision + change; changed → stale 409; closed → 409 |
| D34 | Script empty? (points refresh) | Yes → 409; No → call Gemini |
| D35 | Deck generating? (export, chat, points, restore) | Yes → 409 `job_in_progress`; No → continue |
| D36 | Delete confirmed, and files removed? | No → stop / 503 (row kept); Yes → delete the row |
| D37 | Session analysed? (coaching) | Yes → rank from analysis; No → rank from the profile |
| D38 | Inputs changed (hash)? | Yes → save the areas + assign exercises; No → keep the stored ones |
| D39 | Tick saved? | No → roll back + toast; Yes → keep |
| D40 | Get 3 more allowed? | Not an area → 404; unfinished → 409; none left → 409 `no_more_exercises`; OK → add up to 3 |
| D41 | Next step? | generating → progress card; unpractised ready deck → practise card; open exercises → exercises card; else → create card |

## C.4 Merge, fork and join nodes

**Merge nodes** (several incoming branches continue as one flow):

- **M1:** after D8, the transient retry and the corrective retry merge back into "parse result".
- **M2:** after D9, the fitted count merges into "save outline".
- **M3:** the outline page: arriving from F2 (new) and from the library (existing) merge into "show outline".
- **M4:** the editor: arriving from the script job (`ready`), from import commit, and from the library merge into "show editor".
- **M5:** after D18/D19, the "within tolerance", "fix kept", "fix rejected" and "no time for a fix" branches merge into "save_script".
- **M6:** every failure branch of the script job merges into `_fail` (refund → mark failed → notify).
- **M7:** after D25, the three script modes merge into "insert presentation and slides".
- **M8:** after D27, `done`, `failed` and `unavailable` merge into "editor shows slides".
- **M9:** after D37, profile ranking and analysis ranking merge into "compare hash".
- **M10:** every refunded AI failure (S2 step 7, No) merges into "return error to the Frontend".

**Fork / join nodes** (real parallel work in the code):

| Fork | Parallel branches | Join | Code |
| --- | --- | --- | --- |
| **FK1** after `POST /script` returns 202 | Backend background job (`run_script_job`) ‖ Frontend progress display (Realtime + polling) | **J1** when status becomes `ready` or `failed` | `script_job.start_script` (`background.add_task`), `OutlinePage.jsx` / `EditorPage.jsx` polling |
| **FK2** after the import commit | Script job (mode ai) ‖ slide image rendering (LibreOffice) | **J2** when both finish | `importer.after_commit` (`asyncio.gather`) |
| **FK3** page load | Read the presentation ‖ read its slides | **J3** both loaded → show page | `usePresentation.js` (`Promise.all`) |
| **FK4** dashboard | Read presentations ‖ exercises ‖ focus areas | **J4** all read → `pickNextStep` | `NextStepCard.jsx` (`Promise.all`) |
| **FK5** server start | Stuck-job sweep loop ‖ upload clean-up loop (‖ request handling) | No join (they run for the server's lifetime) | `backend/app/main.py` (`lifespan`, `asyncio.create_task`) |

Inside FK2, the script branch **waits** (up to 60 s) for the image branch's result. Draw this as an
object flow or a note between the two branches, not as a join.

## C.5 Swimlane allocation

| User | Frontend | Backend | Database (Supabase) | External (Gemini / LibreOffice) |
| --- | --- | --- | --- | --- |
| Open page, fill in the brief, click Create outline | Validate the brief; send the request; show the outline | Check the token; validate; read the profile; build the prompt; fit the count | `get_ai_usage`; `reserve_ai_quota`; `create_ai_presentation`; settle `ai_usage` | Gemini: write the outline |
| Rename / reorder / add / remove slides | Optimistic update; autosave; roll back on failure | — | UPDATE/INSERT/DELETE slides; `reorder_slides`; triggers | — |
| Click Try a different outline, confirm | Confirm dialog; send; reload | State check; quota; prompt | `replace_outline` | Gemini: new outline |
| Click Write the script | Flush; send; show progress | `start_script`; background `run_script_job`; fit layouts; length check; notify | `start_script_job`; progress updates; `save_script`; `fail_script_job`; `sweep_stuck_jobs`; notification insert; Realtime | Gemini: script; length fix |
| Choose a file; choose a script mode; Import / Replace | File checks; Storage upload; summary; navigate | Analyze checks; extract; commit; render images; clean-up | Storage; `presentation_imports`; `commit_import`; `save_slide_images` | LibreOffice: convert, render; Gemini: import script |
| Edit text, layout, theme; restore a version | Autosave; layout/theme calls; history dialog | `restore_revision` | UPDATE slides; `change_slide_layout`; `restore_slide_revision`; revisions trigger | — |
| Send a chat message; Apply / Discard; Clear | Flush; send; show reply and proposal | Selection check; quota; prompt; proposal check; corrective call | `reserve_ai_quota`; `save_refine_exchange`; `apply_refine_proposal`; DELETE messages | Gemini: chat reply |
| Refresh points | Flush; send; show the points | Quota; prompt; cut points | `save_points` | Gemini: points |
| Export / Delete | Flush; download / confirm; navigate | Build the .pptx / delete the files and the row | SELECT slides; Storage download / delete; DELETE cascade | — |
| Open Exercises; tick; Get 3 more | Show areas; optimistic tick + roll back | Rank areas; hash compare; assign more | `save_focus_areas`; UPDATE `completed_at`; `assign_more_exercises` | — |
| (none) | — | Sweep every minute; clean-up every hour | `sweep_stuck_jobs`; `stale_imports`; abandon | System timer |

## C.6 Text flowchart (consolidated)

Notation: `[Lane] activity`, `◇` decision, `⊕` merge, `═╦═` fork, `═╩═` join, `●` start, `◉` end.

```
● Speaker opens IntelliSpeak (signed in)
→ [Frontend] Show Dashboard + Next step card
   ═╦═ FK4: read presentations ‖ read exercises ‖ read focus areas ═╩═ J4
   → ◇ D41 next step? → (generating | practise | exercises | create) card
→ [User] Choose action
→ ◇ D2 Which action?
   ├─ New presentation ───────────────────────────────────────────────┐
   ├─ Import ─────────────────────────────────────────────────────────┼─┐
   ├─ Presentations → [Frontend] List + search → open deck → ⊕ M3/M4  │ │
   └─ Exercises → (go to EXERCISES)                                   │ │
                                                                      │ │
NEW PRESENTATION ◀────────────────────────────────────────────────────┘ │
→ [Frontend] GET /usage → [DB] get_ai_usage                             │
→ ◇ D3 generations left? ─No→ button disabled ◉                         │
→ [User] Fill in brief → click Create outline                           │
→ [Frontend] ◇ D4 brief valid? ─No→ show field errors → back to form    │
→ [Backend] ◇ D1 token valid? ─No→ 401 ◉                                │
→ [Backend] ◇ D5 body valid? ─No→ 422 ◉                                 │
→ [Backend] read profile, slide count = clamp(round(1.1×min), 3, 25)    │
→ [DB] reserve_ai_quota: ◇ D6 user limit? ─Yes→ 429 ◉                   │
                         ◇ D7 project limit? ─Yes→ 429 ai_busy ◉        │
→ [External] Gemini outline ◇ D8 ─fail→ refund → error ◉                │
                             (retries ⊕ M1)                             │
→ [Backend] ◇ D9 count ±1? ─No→ corrective retry ⊕ M1                   │
→ [Backend] fit count ⊕ M2 → [DB] create_ai_presentation                │
→ ◇ D10 saved? ─No→ refund → 503 ◉ ; Yes → [DB] settle ai_usage         │
→ ⊕ M3 [Frontend] Show outline                                          │
→ [User] rename / reorder / add / remove                                │
   → [Frontend] optimistic + autosave → [DB] UPDATE / reorder_slides    │
   → ◇ D11 saved? ─No→ undo + reload                                    │
→ [User] ◇ Try a different outline?                                     │
   ─Yes→ ◇ D12 confirmed & status ok? → reserve → Gemini →              │
         [DB] replace_outline → ⊕ M3                                    │
→ [User] Write the script                                               │
→ [Frontend] flush autosave ◇ D13 saved? ─No→ message ◉                 │
→ [Backend] ◇ D14 status? ─generating→ 409 ◉ ─invalid→ 409 ◉            │
→ [DB] start_script_job (lock, reserve, status=generating, 5%)          │
→ [Backend] 202                                                         │
═╦═ FK1 ═══════════════════════════════════════════════                 │
 ║ [Backend] run_script_job                                             │
 ║   → load deck, slides, profile; budgets                              │
 ║   → ◇ D15 AI or imported?                                            │
 ║      AI → progress 30 → [External] Gemini script → fit layouts       │
 ║      Imported → progress 15 → ◇ D16 images within 60 s?              │
 ║                → progress 30 → [External] Gemini import script       │
 ║                → ◇ D17 429 with images? ─Yes→ retry without images   │
 ║   → progress 80 → ◇ D18 within ±15%? ─No→ ◇ D19 <150 s?              │
 ║                    ─Yes→ [External] length fix (keep if closer)      │
 ║   ⊕ M5 → ◇ D20 in time & slides unchanged?                           │
 ║      Yes → [DB] save_script (revisions, slides, status=ready)        │
 ║            → settle (counted) → notification content_ready           │
 ║      No/any error ⊕ M6 → refund → [DB] fail_script_job               │
 ║            → notification content_failed                             │
 ║ ‖                                                                    │
 ║ [Frontend] show progress (Realtime + poll 5 s) until status changes  │
═╩═ J1 ═══════════════════════════════════════════════                  │
→ ◇ status? ─failed→ show error + "Write the script" again (loop)       │
            ─ready→ ⊕ M4 [Frontend] Show editor                         │
                                                                        │
IMPORT ◀────────────────────────────────────────────────────────────────┘
→ [User] choose file → [Frontend] ◇ D22 ext/size ok? ─No→ message ◉
→ [Frontend] upload to Storage presentation-uploads/{user}/{uuid}
→ [Backend] analyze: path → download → size → ◇ D24 old .ppt?
     (LibreOffice? convert : legacy_ppt) → ZIP safety → open → ≤60 slides → extract
→ ◇ D23 all checks pass? ─No→ [DB] import rejected + delete file → message ◉
→ [DB] insert import (analyzed) → [Frontend] summary
→ [User] ◇ Replace? ─Yes→ [Backend] delete upload, abandoned → back to choose file
→ [User] choose mode (ai + length | notes | none) → Import
→ [Backend] copy original → [DB] commit_import
     ◇ D25 mode? ai → reserve (◇ D6/D7) → status generating
                 notes with notes → ready ; else → needs_script  ⊕ M7
→ [Frontend] open editor ⊕ M4
═╦═ FK2 (background) ═══════════════════
 ║ mode ai: run_script_job (imported branch, see FK1)
 ║ ‖
 ║ ◇ D26 LibreOffice? ─No→ render_status=unavailable
 ║   Yes → [External] render PNGs → ◇ D27 ok? ─No→ failed (Retry)
 ║        Yes → [DB] upload images, save_slide_images → done
═╩═ J2 ═════════════════════════════════  ⊕ M8

EDITOR ⊕ M4
→ ◇ D28 imported? (read-only title/bullets) 
→ [User] edit text → [Frontend] autosave → [DB] UPDATE slides (+ triggers)
→ [User] add / remove / reorder / layout / theme / restore version
     → [DB] slides, reorder_slides, change_slide_layout, restore_slide_revision
→ [User] AI chat → ◇ D29 refines left? → flush → [Backend] ◇ D35 generating? ◇ D30 selection ok?
     → reserve refine → [External] Gemini reply
     → ◇ D31 proposal? ─Yes→ ◇ D32 matches? ─No→ corrective call → (drop if still no)
     → [DB] save_refine_exchange → settle → show reply
     → [User] Apply → [DB] apply_refine_proposal ◇ D33 still valid? ─No→ 409 stale
                     Yes → revision + change → "Change applied"
       or Discard → proposal discarded
→ [User] Refresh points → ◇ D34 script empty? → reserve → Gemini → [DB] save_points
→ [User] Export → ◇ D35 → build .pptx → download ◉ (Deck exported)
→ [User] Delete → confirm → [Backend] delete files → ◇ D36 ok? → [DB] delete row → ◉ (Deck deleted)
→ ◉ Deck ready to practise (status ready)

EXERCISES
→ [Frontend] GET /coaching → [Backend] read profile + latest analysis
→ ◇ D37 analysed session? ─Yes→ rank by scores ─No→ rank by profile ⊕ M9
→ ◇ D38 hash changed? ─Yes→ [DB] save_focus_areas (+3 exercises per new area)
→ [Frontend] show up to 3 areas + checklists
→ [User] tick → [DB] UPDATE completed_at → ◇ D39 saved? ─No→ roll back + toast
→ [User] Get 3 more → [DB] assign_more_exercises ◇ D40 → added / 404 / 409
→ ◉ Exercises updated

BACKGROUND (System timer) ═╦═ FK5
 ║ every 60 s: [DB] sweep_stuck_jobs ◇ D21 stuck > 5 min? → failed + refund + notify
 ║ ‖
 ║ start-up: mark unfinished renders failed; every hour: delete uploads > 24 h, abandoned
 (no join: runs for the server's lifetime)
```

## C.7 Drawing tips

- **One diagram or several:** one diagram for all of Module 2 is very large. A common split is:
  1. a **top-level** diagram (C.2 steps 1–3, 35–38), where each functionality is a single
     "call behaviour" action;
  2. separate diagrams for **F2 + F3 + F4**, **F5**, **F7**, **F11** and **F12**.
- **Shared sub-activities:** draw S2 (daily AI limit) and S3 (Gemini call) once, as their own small
  diagrams, and reference them with the rake symbol (⋔) wherever AI is used.
- **Asynchronous points:** the 202 reply to `POST /script` and the background work after an import
  commit are the two places where work continues after the HTTP response. Show them with FK1 and FK2.
- **Signals:** the `content_ready` / `content_failed` notification and the Realtime progress updates
  can be drawn as *send signal* actions (Backend/Database lane) and *accept event* actions (Frontend lane).
- **Time events:** the sweep (every 60 s) and the clean-up (every hour) are *accept time event*
  actions (hourglass symbol) in the Backend lane.
