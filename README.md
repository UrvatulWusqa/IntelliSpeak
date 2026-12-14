# IntelliSpeak

An AI-powered presentation coach. IntelliSpeak gives speakers real-time and post-session feedback on
speech, body language, facial engagement and content, and tracks their progress over time.

Final-year BS Computer Science project, COMSATS University Islamabad.

## Tech stack

| Layer      | Technology                                   |
| ---------- | -------------------------------------------- |
| Frontend   | React 18 + Vite, React Router, lucide-react icons, Inter (self-hosted) |
| Backend    | FastAPI 0.115 on Python 3.12                 |
| Auth + DB  | Supabase (PostgreSQL, Auth, Row-Level Security, Realtime) |
| Bot protection | Cloudflare Turnstile (through Supabase CAPTCHA) |
| Generative AI | Google Gemini 2.5 Flash                   |
| Media storage | Cloudinary                                |

## Repository layout

```
frontend/              React + Vite web app
  src/context/         Auth state (Supabase session + profile)
  src/pages/           Sign-in/up, password reset, Dashboard (M2), Profile/Settings (M14)
  src/components/      App layout, sidebar, header, cooldown, notifications, CAPTCHA
  src/lib/             API client, Supabase client, dashboard maths, password rules (+ tests)
backend/               FastAPI service
  app/core/auth.py     Supabase JWT verification middleware
  app/api/routes.py    /api/health (public) and /api/me (authenticated)
  app/api/auth_routes.py  POST /api/auth/login with account lockout (public)
  app/api/content_routes.py  Module 2 endpoints under /api/content
  app/services/        Server-side Supabase calls
  app/services/llm/    Gemini gateway and the fake used in tests and demo mode
  app/services/content/  Timing maths and daily AI limits
  tests/               pytest suite (tests/db: migration tests on a throwaway Postgres)
  analysis/            Module 4 speech pipeline (runs on Modal or a local GPU), its Dockerfile and dev tools
  modal_app/           Modal app: analyze_session job, analyze_file and the model benchmark
  scripts/r2_setup.py  One-off R2 bucket CORS and lifecycle setup
  samples/             Your own test recordings (git-ignored)
shared/                Data shared by the backend and the frontend (timing cases, slide-design themes)
supabase/migrations/   SQL schema, applied in filename order
.env.example           Every environment variable the project uses
```

## Module 1 at a glance

Module 1 (User Registration, Profile and Personalization) covers mockups M1, M2 and M14.

- **Sign-in and registration:** email and password or Google, show/hide password, Remember me
  (30 days, otherwise the session ends with the tab), password reset by single-use link, strong
  passwords, duplicate-email check, and CAPTCHA when configured.
- **Account lockout (FR1.7):** password sign-in goes through `POST /api/auth/login`. After 5
  consecutive failures the email is locked for 15 minutes and the owner gets an in-app notification.
  Unknown and real emails are treated the same, so the response never reveals whether an account exists.
- **Dashboard:** real totals, average score and practice time with period comparison, skill breakdown,
  live analysis progress, coaching insight, report-ready notice and recent sessions. Empty states
  show until later modules create sessions.
- **Notifications:** bell with unread count, live updates, marked read when opened.
- **Cooldown:** a fixed 12 hours after each practice session, counted on the server clock. It locks
  Start Recording but not navigation.
- **Profile and settings:** personal details, skill level, feedback categories, coaching preferences
  and real-time alert toggles. Practice reminders appear when a user returns after 3 or more days.

## Prerequisites

- Node.js 18 or newer
- Python 3.12
- A free [Supabase](https://supabase.com) project
- A Gmail account (or other SMTP provider) for sign-up and password emails
- A Google Cloud project for "Continue with Google"
- (Optional) a free Cloudflare account for Turnstile CAPTCHA

## Setup

Just want to run it? [RUNNING.md](RUNNING.md) is a short step-by-step guide with a troubleshooting
table. The steps below are the full setup, including a new Supabase project.

### 1. Environment variables

```bash
cp .env.example .env
```

Fill in `.env` from your Supabase dashboard (**Project Settings → API**). The frontend and backend both
read this one file. Never commit `.env`; it is git-ignored.

- `SUPABASE_URL`, `VITE_SUPABASE_URL`: your project URL.
- `SUPABASE_ANON_KEY`, `VITE_SUPABASE_ANON_KEY`: the publishable (anon) key.
- `SUPABASE_SERVICE_ROLE_KEY`: the secret (service role) key. Server only: it bypasses RLS, so never
  put it in a `VITE_` variable.
- `SUPABASE_JWT_SECRET`: only for projects still on the legacy HS256 JWT secret. Newer projects use
  asymmetric keys, which the backend verifies through JWKS automatically.
- `VITE_TURNSTILE_SITE_KEY`: optional; see step 3.

### 2. Database

Apply every file in `supabase/migrations/` **in filename order**, preferably with the Supabase CLI:

```bash
supabase link --project-ref <your-ref>   # once
supabase db push --dry-run               # lists the migrations that will run
supabase db push
```

`db push` records each migration in the project's migration history, so it only ever runs new ones.
If you apply a migration in the Dashboard's **SQL Editor** instead, record it afterwards, or the next
`db push` will try to run it again:

```bash
supabase migration repair --status applied <version>   # e.g. 20261212000000
supabase db push --dry-run                             # should report "Remote database is up to date"
```

This creates the tables, turns on RLS, adds the lockout functions (callable only by the service role),
creates the notifications table and enables Realtime for notifications and sessions.

The third migration (`20261204000000_module2_content.sql`) adds Module 2: presentations and slides,
revisions, AI chat, imports, AI usage with the daily-limit functions, the exercise catalogue,
the `presentation-uploads` and `slide-images` storage buckets, and Realtime for presentations. It
uses `regexp_count`, so the project must be on Postgres 15 or later (every current Supabase project is).

The fourth migration (`20261205000000_module2_outline.sql`) adds `create_ai_presentation` and
`replace_outline`, which save an AI outline and its slides in one transaction. Only the service role
can call them. Creating an outline fails with a 503 until it is applied.

The fifth migration (`20261206000000_module2_script_job.sql`) adds the script job: `job_usage_id` on
presentations and the service-role functions `start_script_job`, `save_script`, `fail_script_job`
and `sweep_stuck_jobs`. Until it is applied, "Write the script" fails with a 503 and the backend logs
a failed stuck-job sweep every minute.

The sixth migration (`20261207000000_module2_editor.sql`) adds the editor's version history: a trigger
that keeps the newest 20 versions per slide, `change_slide_layout` (called by the browser; saves a
version, then switches the layout) and the service-role function `restore_slide_revision`. Until it is
applied, changing a slide's layout and restoring a version fail.

The seventh migration (`20261208000000_module2_refine.sql`) adds the AI chat: the service-role functions
`save_refine_exchange`, `apply_refine_proposal` and `save_points`. Until it is applied, sending a chat
message, applying a change and refreshing teleprompter points fail with a 503.

The eighth migration (`20261209000000_module2_import.sql`) adds PPTX import: the service-role
functions `commit_import` and `save_slide_images`, and stops the browser from adding or deleting
slides on imported decks (their slide images and exported notes are matched by position). Until it
is applied, the Import button on the import page fails with a 503.

The ninth migration (`20261210000000_module2_import_images.sql`) adds `ai_usage.images_sent`, the
number of slide images an import script request carried. Until it is applied, imports work as
before but the image count isn't recorded (the backend logs a warning and settles without it).

The tenth migration (`20261211000000_module2_coaching.sql`) adds coaching: the service-role
functions `save_focus_areas` (stores the ranked focus areas and assigns 3 exercises to each new
one) and `assign_more_exercises` ("Get 3 more"). Until it is applied, the Exercises page shows
"IntelliSpeak can't reach its database right now".

The eleventh migration (`20261212000000_module4_speech.sql`) adds Module 4's recordings and analysis
jobs: media, consent and retention columns on `sessions`, the `analysis_module_runs` and
`transcripts` tables, `analysis_results.scoring_version`, and the service-role job functions
(`claim_run`, `claim_next_run`, `heartbeat_run`, `set_run_progress`, `end_run`,
`finish_session_if_complete`). It also stops the browser from creating sessions directly.

The twelfth migration (`20261213000000_module4_overall_score.sql`) makes
`finish_session_if_complete` fill `sessions.overall_score` from the speech result until Module 8
adds the overall one. The thirteenth (`20261214000000_module4_retry.sql`) adds `retry_session_runs`,
which puts a failed session's runs back in the queue for the report's Retry button.

The fourteenth migration (`20261217000000_module2_invalid_briefs.sql`) adds the daily allowance of
briefs the server refuses (Module 2 FR2.8.5): the `invalid_brief` kind and bucket on `ai_usage` and
the service-role function `record_invalid_brief`. Valid briefs work without it; until it is
applied, a brief the server refuses gets a 503 instead of its message.

> Email sign-in returns "temporarily unavailable" until the second migration is applied. This is
> deliberate: the backend fails closed instead of skipping the lockout.

### 3. Supabase Auth settings

**Authentication → URL Configuration**
- Site URL: `http://localhost:5173`
- Redirect URLs: `http://localhost:5173/**`

**Authentication → Providers → Email**
- Keep **Confirm email** on.
- Minimum password length: `8`. Password requirements: *Lowercase, uppercase letters and digits*.

**Authentication → Emails → SMTP Settings** (the built-in mailer only sends a few emails per hour)
- Turn on custom SMTP. For Gmail: host `smtp.gmail.com`, port `465`, username your Gmail address,
  password a [Google app password](https://myaccount.google.com/apppasswords) (needs 2-Step Verification).

**Authentication → Providers → Google**
1. In [Google Cloud Console](https://console.cloud.google.com/apis/credentials), configure the OAuth
   consent screen, then create an **OAuth client ID** of type *Web application*.
2. Authorized redirect URI: `https://<your-project-ref>.supabase.co/auth/v1/callback`.
3. Paste the client ID and secret into Supabase and enable the provider.

**Authentication → Attack Protection** (optional but recommended)
1. Create a Turnstile widget in the [Cloudflare dashboard](https://dash.cloudflare.com/?to=/:account/turnstile)
   for `localhost` (and your deployed domain later).
2. In Supabase, enable CAPTCHA protection, choose Turnstile and paste the **secret** key.
3. Put the **site** key in `VITE_TURNSTILE_SITE_KEY` and restart `npm run dev`.

**Rate limits:** password sign-ins reach Supabase from the backend's IP address, so all users share
Supabase's per-IP sign-in limit. Keep the default sign-in limit (or raise it); the backend's own
per-email lockout is the main defence.

### 4. Backend

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8000
```

Check it: <http://localhost:8000/api/health>. Interactive docs are at <http://localhost:8000/docs>.
The backend must be running for email sign-in to work.

Run the tests:

```bash
pytest
```

The tests in `tests/db` apply every migration to a **throwaway Postgres cluster**: they run
`initdb` in a temporary folder, start it on a free port (localhost only), add a small stand-in for
the Supabase parts the migrations use, and delete it all afterwards. They never touch an existing
Postgres service or the Supabase project. They need PostgreSQL 15 or later installed (no service or
password needed); the binaries are found through `PG_BIN` (the `bin` folder, for example
`C:\Program Files\PostgreSQL\18\bin`), then `PATH`, then the usual install folders. Without
Postgres these tests are skipped. Run only them with `pytest -m db`, or skip them with
`pytest -m "not db"`.

On Windows, Python has no time-zone database of its own; the `tzdata` package in
`requirements.txt` provides it (the daily AI limits reset at midnight US Pacific time).

#### Brief checks (Module 2)

Before an outline is generated, the brief is checked by rules (at least 2 words; no junk such as
"a123$", keyboard mashing, unlikely letter sequences or long repeats; no topic whose words are all
unrecognised when one of them looks made up, while names alone such as "Mrs Dalloway" go to Gemini;
technical terms such as "COVID-19", "5G" and "C++" are fine; a custom audience of 3 to 100
characters; English and Roman Urdu both pass) and then by Gemini inside the same outline request.
Gemini's verdict comes back as a 200 `{status, reason, suggestions}` instead of the outline:
`invalid` (no meaning), `needs_clarification` (vague, with suggestions that refine the user's topic,
and Generate anyway) or `rejected` (harmful). The rule values live in `RULES` in
`backend/app/services/content/brief_rules.py` and the word lists in `brief_words/`: the English list
is the stems of LibreOffice's SCOWL-based en_US dictionary (rebuild it with
`python scripts/build_brief_words.py <path to en_US.dic>`; licence in `english-LICENSE.txt`), the
Roman Urdu and stopword lists are written by hand. The browser's copy, `frontend/src/lib/briefRules.js`
with `frontend/src/lib/briefWords/`, is kept equal by tests and by the shared cases in
`backend/tests/fixtures/brief_rules_cases.json`; copy the lists across after editing them. The
browser loads the lists on demand; if they fail to load or take more than 5 seconds, it checks
without them and the server's checks decide.
A refused brief uses no generation; each user may send `USER_DAILY_INVALID_BRIEFS` (default 5) a day.
After that, no new outline can be created until the daily reset, even from a clear brief.

#### LibreOffice (optional, for imports)

Importing PowerPoint files works without it, but with
[LibreOffice](https://www.libreoffice.org/download/) 7.6 or later installed on the machine running the
backend, old `.ppt` files are converted to `.pptx` and every imported slide is shown as a picture in
the editor. Without it, `.ppt` files are refused with a clear message and slides show as text.

- **Windows:** install it to the default folder, `C:\Program Files\LibreOffice`. The backend finds
  it there and uses `program\soffice.com`, the console launcher (`soffice.exe` can hang when started
  without a window).
- **Elsewhere, or another folder:** set `SOFFICE_PATH` in `.env` to the full path of `soffice`
  (`/usr/bin/soffice` on Linux, `/Applications/LibreOffice.app/Contents/MacOS/soffice` on macOS).
- Slide images also need PyMuPDF (`pymupdf` in `requirements.txt`).

The backend checks for LibreOffice once at startup; `GET /api/health` shows the result under
`libreoffice`. Restart the backend after installing it. Every conversion runs with its own temporary
profile, one at a time, and is killed if it takes too long. Keep LibreOffice updated: it reads
uploaded files, and its updates include security fixes. The converter tests are marked
`libreoffice` and are skipped when it isn't installed (`pytest -m "not libreoffice"` skips them too;
they take about 40 seconds).

#### Prompt check (real Gemini API)

After any change to the prompts in `app/services/llm/prompts.py`, run the 10-brief check by hand:

```bash
python -m tests.prompt_eval              # all 10 briefs, about 20 to 30 requests
python -m tests.prompt_eval --only b01,b04 --no-fix
```

It sends each brief in `tests/prompt_eval/briefs.json` through the same outline and script code as
the app, using the `GEMINI_API_KEY` in `.env` (it refuses to run with `GEMINI_FAKE=1`), and writes a
Markdown report to `tests/prompt_eval/reports/`. The report checks slide count, length within ±15%
and figures that aren't in the brief; a person then reads each script for readability and
transitions. Nothing is saved to Supabase, but the requests do count against the free plan's daily
Gemini limit, so run it at most once a day. `pytest` covers the harness itself with recorded replies.

#### Module 4 analysis (Modal, development)

Speech analysis runs on [Modal](https://modal.com) (a T4 GPU); the backend and frontend stay on the
laptop. Everything below runs from `backend/` with the dev requirements installed
(`pip install -r requirements-dev.txt`).

1. **Modal:** `python -m modal setup` once, then use the `dev` environment for everything while
   developing (`main` is for the deployed app). Create the two secrets in each environment from
   your `.env` values: `intellispeak-supabase` (`SUPABASE_URL`, `SUPABASE_SERVICE_ROLE_KEY`) and
   `intellispeak-r2` (`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET`: the
   object-only key, never the admin one). Use `--from-json` with a temporary file so keys never go
   on the command line, then delete the file.
2. **R2 bucket (once):** with an R2 admin token in `R2_ADMIN_ACCESS_KEY_ID` /
   `R2_ADMIN_SECRET_ACCESS_KEY`, run `python scripts/r2_setup.py --dry-run`, then without
   `--dry-run`. It sets CORS for `CORS_ORIGINS` and deletes objects after 15 days. Delete the admin
   token afterwards.
3. **Test clips:** put recordings in `backend/samples/` (git-ignored) and convert them to the WAV
   the browser will upload: `python -m analysis.dev.to_wav samples/talk.mp4`.
4. **VAD model on the laptop (once):** the quality check (spec 6.3) uses Silero VAD through
   onnxruntime. The image fetches it at build time; for tests and `replay` on the laptop run
   `python analysis/dev/fetch_models.py --vad analysis/dev/models/silero_vad.onnx` (git-ignored,
   checked by hash). Tests that need it are skipped without it.
5. **Commands** (each takes `--env dev`):

```bash
python -m modal deploy --env dev modal_app/analysis_app.py     # the job function the backend spawns
python -m modal serve  --env dev modal_app/analysis_app.py     # reloads on code changes
python -m modal run    --env dev modal_app/analysis_app.py::analyze_file --path samples/talk.wav --save-transcript
python -m modal run    --env dev modal_app/analysis_app.py::benchmark   # spec 10.3, writes docs/module-4/benchmark-results.md
python -m modal run    --env dev modal_app/analysis_app.py::pad_check   # leading-silence test, docs/module-4/padding-test.md
python -m analysis.dev.replay talk                             # CPU only: quality check, measures, voice, score and feedback
python -m analysis.dev.replay talk --events                    # plus timestamped events and observation texts (local only)
python -m analysis.dev.replay talk --level advanced --full     # recommendations for another level, long texts
```

Modal's free credit is small, so use 1- to 2-minute clips, save transcripts once and work on the
metrics with `replay`, which costs nothing. Saved transcripts (`analysis/dev/transcripts/*.json`)
contain real speech and are git-ignored. The first `modal run` builds the image from
`analysis/Dockerfile` (models are downloaded and converted then); later code changes don't rebuild it,
but any change to the Dockerfile or its two requirements files rebuilds the whole image (a few minutes
of build time), so batch those changes.

What a run does (spec 6.1): download the WAV, the quality check (speech share and length, loudness,
clipping, noise), transcription, then the speech measures (spec 6.5 to 6.7, 6.9: fillers split into
certain and likely, repeats, false starts, pauses, pace, the pace chart, pace consistency and possible
hesitations), then pitch and loudness (6.8: pitch variation in Hz, pitch range in semitones, loudness
variation in dB, and the windows the observations use), then the score and feedback (6.10 to 6.12:
four subscores and the score, observations, a two-sentence summary, strengths and up to three
recommendations with exercises at the user's level). The run saves the speech result (6.13) in
`analysis_results.metrics`, and the session's overall score is the speech score until Module 8.
Every scoring number is in `analysis/scoring/speech_v2_1.yaml`; change it there and bump the version.
A recording with no speech (`no_speech`) or too quiet to use
(`audio_too_quiet`) stops before transcription, isn't retried, and gets a speech result saying why;
the session ends as Failed with a notification. Quality warnings (`clipped`, `noisy`, `short`) are
kept for the report (from Phase 6). Transcription progress moves from 20% to 58% on an estimate,
because the model has no progress callback. The first pYIN call (hesitations, pitch) compiles for about 30 s on a
new laptop install; numba caches it after that, and the image caches it at build time. Pitch tracking
runs only over speech and takes about 3% of the audio's length on Modal's CPU.

#### Module 4 accuracy study (spec 10.2)

The team records and labels 10 talks, then plain Whisper and CrisperWhisper are compared on them
with the app's own filler, repeat and pause rules. How to record and label, and the commands, are in
[docs/module-4/accuracy-study.md](docs/module-4/accuracy-study.md): `python -m analysis.dev.study
check`, then `modal run --env dev modal_app/study_app.py` (a separate app, never deployed; about 3 GPU
minutes for 10 clips), then `python -m analysis.dev.study compare`, which writes
`docs/module-4/accuracy-study-results.md` (numbers only). `python -m analysis.dev.weights` adds a weight
sensitivity section to the same file: every talk's score and rank under 10 weight sets, with Kendall's tau-b
(CPU only, from the saved transcripts; the weights themselves aren't changed). The score calibration
behind speech-v2.1 is reproduced with `python -m analysis.dev.calibration measure` (once; stores the
talks' metrics next to the transcripts, git-ignored), then `python -m analysis.dev.calibration` (speech-v2
against the scoring file: scores, ranks, subscores, tau-b, targets, recommendations gained or lost) and
`python -m analysis.dev.calibration_grid` (the round-value search). All CPU only.

#### Module 4 uploads (backend)

The Upload page sends the recording straight to R2 with presigned links; the backend only signs
them and checks what arrived (`app/api/recording_routes.py`, `app/services/recordings.py`):

| Endpoint | What it does |
| --- | --- |
| `POST /api/recordings` | Needs consent; creates the session and returns 15-minute upload links for `audio.wav` and the video |
| `POST /api/recordings/{id}/audio-complete` | Checks the WAV (size, type, 16 kHz mono 16-bit header, length), queues the speech run and starts it |
| `POST /api/recordings/{id}/video-link` | A fresh video link, for compression that outlasts the first one |
| `POST /api/recordings/{id}/video-complete` | Checks the video (size, type) and marks the media ready |
| `GET /api/recordings/{id}/playback` | A 1-hour viewing link for the report: the video, or the audio when no video was stored; 410 `recording_deleted` after retention |
| `POST /api/recordings/{id}/retry` | Re-queues a failed or partial session's failed runs and starts them, while the audio is still stored |
| `DELETE /api/recordings/{id}` | Deletes the R2 files, then the session (Cancel) |
| `GET /api/analysis/usage` | This month's analyses against the Modal allowance (`{runner, used, limit, resets_at}`) |

`audio-complete` starts the analysis with `ANALYSIS_RUNNER`: `modal` spawns the deployed
`analyze_session` function in `MODAL_ENVIRONMENT` (deploy it first, see above), using the
`python -m modal setup` profile or `MODAL_TOKEN_ID` / `MODAL_TOKEN_SECRET`; `local` only queues the
run for the local worker. The backend needs the object-only `R2_*` key in `.env`.

#### Module 4 operations (Phase 8)

- **Monthly allowance:** every Modal claim is logged in `analysis_claims`. Once this month's count
  (UTC) reaches `MODAL_MONTHLY_RUN_LIMIT` (120 in `dev`, 150 in `main` unless set), new uploads and
  retries get 429 `analysis_busy` with `resets_at`. The Upload page warns when 10 or fewer are left.
  The local runner has no cap.
- **Watchdog:** a backend task every minute (`WATCHDOG_ENABLED`, on by default). It fails runs older
  than 15 minutes with `timeout` and re-queues a run with no heartbeat for 2 minutes (or fails it
  after its second attempt). With Modal it also re-spawns runs still queued after 2 minutes. Each run
  records the environment that dispatched it (`MODAL_ENVIRONMENT`, or `local`), and a watchdog only
  touches its own. A laptop on `dev` and the deployed app on `main` can share the database without
  re-sending each other's runs, and the local worker only takes runs queued for it. A run queued
  under one runner stays with it: after switching `ANALYSIS_RUNNER`, finish or retry old runs.
- **Retention:** a backend task at start-up and then hourly (`RETENTION_ENABLED`, on by default)
  deletes the R2 files of uploads past `retention_expires_at` (14 days, `RECORDING_RETENTION_DAYS`)
  and sets `media_status = deleted`, 50 at a time. Scores, transcripts and reports are kept, and
  playback answers 410 `recording_deleted`. A file R2 can't delete is retried on the next pass. The
  bucket's 15-day lifecycle rule is the backup. It needs the object-only `R2_*` key.
- **Health:** `GET /api/health` adds `database` and `storage` (`{ok, ms}`, cached 30 s), `analysis`
  (the runner, plus the Modal environment or the local GPU) and `status: "degraded"` when either
  service doesn't answer.
- **API image:** `docker build -t intellispeak-api backend` then
  `docker run --env-file .env -p 8000:8000 intellispeak-api`. It contains LibreOffice and `app/`
  only. `.env` is never copied in; pass settings at run time.

#### Module 4 local analysis worker (optional fallback)

When the month's Modal allowance runs out, or to work offline, analysis can run on the laptop's
NVIDIA GPU (spec 7.1):

1. In `backend/.venv`: install PyTorch's **CUDA** build (not the default CPU one), then the pipeline:
   `pip install torch --index-url https://download.pytorch.org/whl/cu128` and
   `pip install crisperwhisper==2.1.0 "transformers>=4.46,<5" librosa==1.0.1 soundfile onnxruntime`. You also need a
   current NVIDIA driver, and the VAD model from step 4 above.
2. Set `ANALYSIS_RUNNER=local` in `.env` and restart the backend. Uploads then queue runs instead of
   spawning Modal.
3. `python -m app.worker --check` checks the settings and GPU. `python -m app.worker` loads the model
   once, then polls for runs every 2 s and runs one at a time.

Ctrl+C finishes the current step, puts the run back in the queue and exits. Press it twice to quit
at once; the watchdog re-queues that run after 2 minutes. Without a CUDA GPU the worker refuses to
start, unless you set `ANALYSIS_DEVICE=cpu` on purpose (several times slower than real time).

### 5. Frontend

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:5173>, create an account, and confirm it from the email you receive.

Run the tests with `npm test`. The browser checks in `frontend/e2e/` use Playwright with the
installed Microsoft Edge:

| Command | What it does | Backends |
| --- | --- | --- |
| `npm run check:flow` | The whole journey: brief, outline edit, script, editor, AI chat, export, import with speaker notes, exercises; then the brief checks (inline errors, the three AI verdicts as 200s with no console error, suggestions and Generate anyway, a real 500, the invalid-brief limit) | Mocked |
| `npm run check:layout` | Every Module 2 page at 1920, 1366, 820 and 390 px and at 200% zoom: sideways scrolling, cut-off controls, targets under 24 px | Mocked |
| `npm run check:editor-layout` | The editor and its AI chat drawer at six sizes | Mocked |
| `npm run check:import` | The import page and imported decks | Mocked |
| `npm run check:upload` | The Upload page: refused files, MP4/MOV/WebM converted in Edge (WAV and 720p copy), leaving mid-upload, Cancel, at 1366 and 390 px | Mocked |
| `npm run check:report` | The report page: Speech & Voice tab with sample results at 1366 and 390 px, tabs by keyboard and URL, playback from an observation, a deleted recording, live progress through a mocked Realtime socket, Retry, not found, `/reports` and the Dashboard links | Mocked |
| `npm run check:report-layout` | The Upload page (empty, file chosen, allowance used up) and every report state (Speech & Voice, Overview, coming soon, deleted recording, processing, Retry, no speech) plus the Dashboard, at 1920, 1366, 820 and 390 px and at 200% zoom: sideways scrolling, content cut off, targets under 24 px, page errors | Mocked |
| `npm run check:live-report -- <clip>` | One upload through the real Upload page, R2 and the Modal dev app, watched live on the report page; every Speech & Voice section, playback from two observations, and Retry on a second (tone-only) session; screenshots at 1366 and 390 px; then both sessions, their files and the test user are deleted (a few cents of Modal credit) | Live |
| `npm run check:live` | The journey against the real Supabase project with a temporary test user | Live |
| `npm run check:live-upload -- <clip>` | One upload through the real R2 bucket and the Modal dev app: files in R2, speech run, transcript, report ready, then everything deleted (a few cents of Modal credit; use a clip just over the 2-minute minimum). With `e2e/fixtures/talk.webm --expect no_speech`, the "speech unavailable" path instead | Live |

For the mocked checks, start the app pointed at fake hosts first (nothing reaches a real project):

```bash
VITE_SUPABASE_URL=https://mock.supabase.test VITE_SUPABASE_ANON_KEY=mock \
  VITE_API_BASE_URL=https://api.mock.test npx vite --port 5199 --strictPort
```

Screenshots go to `frontend/e2e/screenshots/` (not committed).

`check:upload`, `check:report` and `check:report-layout` need the test videos first (a synthetic colour pattern and tone, git-ignored):
`backend/.venv/Scripts/python.exe frontend/e2e/make-test-videos.py`.

`npm run check:live` needs every migration applied. It starts its own backend on port 8010 with
`GEMINI_FAKE=1` and no Gemini key (recorded AI replies, no quota spent) and its own app on port
5198, creates a confirmed test user `e2e-<random>@example.com` with the service role key, runs the
journey, then deletes the user's files and the user and stops both servers, even when a step
fails. The service role key stays in the Node process; it is never passed to Vite or the browser.
`node e2e/live-run.mjs --servers-only` checks that both servers start, without calling Supabase.

## How authentication works

1. **Email and password:** the React app posts the credentials (and a CAPTCHA token, if enabled) to
   `POST /api/auth/login`. The backend checks the lockout, signs in with Supabase, and returns the
   session tokens, which the app passes to supabase-js with `setSession`.
2. **Google, sign-up and password reset** go straight from the browser to Supabase Auth.
3. The frontend reads and writes the user's own rows directly through Supabase; RLS limits every
   query to that user.
4. For backend calls, `frontend/src/lib/api.js` sends the token as `Authorization: Bearer <token>`.
   `SupabaseAuthMiddleware` verifies the signature, expiry, audience and issuer for every `/api` route
   except `/api/health` and `/api/auth/login`.

## Database overview

| Table              | Purpose                                                     | User access via RLS        |
| ------------------ | ----------------------------------------------------------- | -------------------------- |
| `profiles`         | Personal info, skill level, goals, coaching and alert preferences, cooldown end | Read and edit own row (preference columns only) |
| `sessions`         | Practice sessions, recordings and uploads, analysis progress | Read, create, rename, delete own |
| `analysis_results` | Per-module scores and metrics for a session                 | Read own                   |
| `feedback`         | Feedback items and recommendations for a session            | Read own                   |
| `notifications`    | In-app notifications                                        | Read own, mark as read     |
| `login_attempts`   | Failed sign-in counter and lock per email                   | None (backend only)        |

Status, scores, progress, `cooldown_until`, notifications and analysis output are written by the
backend with the service-role key, so users cannot change them from the browser (for example, they
cannot skip a cooldown).

## Roadmap

- [x] Phase 0: monorepo, environment template, README
- [x] Module 1: registration, sign-in with lockout, profile and personalization, dashboard
- [ ] Module 2: AI script, outline and slide generation (Gemini). Done so far: foundations, navigation, presentations library, brief and outline, script job
- [ ] Module 3: live practice and real-time assistance
- [ ] Module 4: speech intelligence and vocal performance analysis
- [ ] Modules 5 to 9: body language, facial engagement, content analysis, evaluation and feedback
- [ ] Module 10: video upload, history and analytics
