# IntelliSpeak: pause notes (15 December 2026)

The project was paused after the 30% evaluation. Nothing was deleted. This file records where things
stand and how to pick them up again.

## Where the project stands

| Module | State |
| --- | --- |
| 1. Accounts, profile, dashboard | Done |
| 2. AI outline, script and slides (Gemini) | Done, including the brief checks: rule checks, the AI's verdict, 5 invalid briefs a day, then new outlines paused until the reset; talk length 2, 5, 8 or 10 minutes |
| 3. Live practice | Skipped for now |
| 4. Speech analysis of uploaded recordings (Modal) | Done. Scoring version **speech-v2.1** (`backend/analysis/scoring/speech_v2_1.yaml`), model CrisperWhisper turbo |
| 5 onward | Not started |

**Branches on GitHub:**

- `main` holds everything: Module 4 (PR #4) and the Module 2 brief checks (PR #5). Latest code commit:
  `eddb817` (merge of PR #5, whose last commit is `8c51cc1`).
- `module-4` holds Module 4 up to `faa0244` plus this file. It does **not** have the brief-check
  commits (`7cbb43d`, `8c51cc1`) or their migration `20261217000000_module2_invalid_briefs.sql`,
  which is already applied to the live database. Resume from `main` (see below).
- `module-2-brief-validation` is merged into `main` and can be ignored.

Not in git on purpose: `docs/IntelliSpeak-overview.pdf`, `.env`, `backend/samples/`, saved
transcripts, study clips and labels, `calibration.metrics.json`, models, e2e fixtures and screenshots.
They stay on this laptop only; back them up separately if needed.

## Open items

- **Accuracy study (Module 4 spec 10.2):** the hand labels for the 10 talks and the human ratings are
  still to do. See `docs/module-4/accuracy-study.md`.
- **Deferred refactors:** split `frontend/src/pages/EditorPage.jsx` and
  `backend/app/services/supabase_gateway.py`; shorten the long functions; add a linter (the frontend
  has none, so a missing import only shows in the browser checks and the page render test); reduce
  the bundle size (Vite warns about large chunks; the word lists are a separate lazy chunk).
- **Local GPU runner** (`python -m app.worker`, `ANALYSIS_RUNNER=local`) is untested on a real GPU.
- **Modal `main`** is deployed but was not exercised during the review; every live check used `dev`.
- **Exercise catalogue** needs a content review.
- **Module 3** and **Modules 5 onward**.

## What was stopped

- Both Modal apps (`intellispeak-analysis` in `dev` and `main`) were stopped with `modal app stop`.
  Their secrets (`intellispeak-supabase`, `intellispeak-r2`) were kept.
- The watchdog and retention are not scheduled anywhere else: they run inside the FastAPI backend
  (`app/main.py`) and stop with it. There is no `pg_cron`, Edge Function or GitHub Actions workflow.

## How to resume

All commands from the repository root unless a folder is given. On Windows use Git Bash, or the
PowerShell forms in brackets.

1. **Code:**

   ```bash
   git checkout main
   git pull
   ```

2. **Supabase:** open the project in the dashboard; if it was paused, restore it and wait until it
   is healthy. Check that no migration is pending: `npx supabase db push --dry-run` (dry run first;
   apply only after reading the output).

3. **Backend** (terminal 1):

   ```bash
   cd backend
   .venv/Scripts/activate              # PowerShell: .venv\Scripts\Activate.ps1
   pip install -r requirements-dev.txt
   uvicorn app.main:app --reload --port 8000
   ```

   Check <http://localhost:8000/api/health> (`database` and `storage` should be ok).

4. **Frontend** (terminal 2):

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

   Open <http://localhost:5173>.

5. **Modal** (from `backend/`, with the venv active). Log in again if the token expired
   (`python -m modal setup`), then redeploy both environments:

   ```bash
   python -m modal deploy --env dev  modal_app/analysis_app.py
   python -m modal deploy --env main modal_app/analysis_app.py
   python -m modal app list --env dev
   python -m modal app list --env main
   ```

   The backend uses `MODAL_ENVIRONMENT` (default `dev`). If the secrets are gone, recreate them as in
   the README ("Module 4 analysis").

6. **Tests:**

   ```bash
   cd backend
   PG_BIN="C:/Program Files/PostgreSQL/18/bin" .venv/Scripts/python.exe -m pytest -q
   cd ../frontend
   npx vitest run
   npm run build
   ```

7. **Mocked browser checks:** start the app against fake hosts in its own terminal, then run the
   checks:

   ```bash
   cd frontend
   VITE_SUPABASE_URL=https://mock.supabase.test VITE_SUPABASE_ANON_KEY=mock \
     VITE_API_BASE_URL=https://api.mock.test npx vite --port 5199 --strictPort
   # in another terminal, from frontend/:
   npm run check:flow
   npm run check:layout
   npm run check:editor-layout
   npm run check:import
   npm run check:upload
   npm run check:report
   npm run check:report-layout
   ```

   `check:upload`, `check:report` and `check:report-layout` need the test videos once, made from
   the repository root: `backend/.venv/Scripts/python.exe frontend/e2e/make-test-videos.py`.

8. **Live checks** (real Supabase; the last two also use R2 and the Modal `dev` app, a few cents of
   credit each):

   ```bash
   cd frontend
   npm run check:live
   npm run check:live-upload -- <clip just over 2 minutes>
   npm run check:live-report -- <clip>
   ```

   Each creates a temporary test user and deletes it, with its files, at the end.

## External services to keep in mind

- **Supabase** (project `IntelliSpeak`): free projects pause after about a week without activity.
  Restore from the dashboard; a project paused for a long time may no longer be restorable there, so
  check the dashboard before it has been paused for months.
- **Cloudflare R2** (bucket `intellispeak-recordings`): the bucket's lifecycle rule deletes every
  recording 15 days after upload, whether the backend runs or not. Scores, transcripts and reports
  are in Supabase and stay. When the backend starts again, its retention task marks those sessions'
  media as deleted.
- **Modal:** the free credit is small (about $5 a month). Both apps are stopped, so nothing runs or
  bills. Redeploying costs a little image-build time if the image cache was dropped; each analysis
  uses about a minute of T4 time.
- **Gemini:** the API key lives only in the root `.env`. On the free plan the daily limits apply and
  Google may use prompts to improve its products. Check in AI Studio that the key still works before
  resuming; create a new one if it was revoked, and never commit it.
