# IntelliSpeak: Module 4 Implementation Report

**Module:** Speech Intelligence and Vocal Performance Analysis (SRS Module 4: FE-1 to FE-7, SI-5; with Upload Recording M7, the analysis job system and the Speech & Voice tab of M9)
**Branch:** `module-4`, phases 1 to 8 committed, Phase 9 (hardening) waiting for its commit; not yet merged into `main`
**Date:** 9 December 2026
**Specification:** `docs/module-4/MODULE4_SPEC.md` (updated as each phase was built)

---

## 1. Summary

Module 4 is built in all nine phases of the build plan (spec 10.4). The 10.2 accuracy study is the exception: its tooling is ready, and it runs once the team has recorded the clips. The module covers:

- **Upload Recording (M7):** the user drops a video of 2 to 10 minutes. The browser extracts a 16 kHz WAV and uploads it first, so analysis starts at once. It then compresses the video to 720p and uploads it to a private Cloudflare R2 bucket.
- **Analysis jobs:** one run per analysis module, built once for Modules 5 to 8 as well. They have retries, live progress, notifications, a watchdog and a monthly cap on Modal use. Each run can go to Modal (dev or main environment) or to a local GPU worker, using the same pipeline code.
- **Speech analysis:**
  - a verbatim transcript with word times from CrisperWhisper turbo on a T4 GPU;
  - fillers (certain and likely), repeats and false starts;
  - pauses, pace, a pace chart and pace consistency;
  - possible hesitations, plus pitch and loudness variation;
  - a speech score out of 100 with four subscores, up to 8 timestamped observations, a summary, strengths and up to 3 recommendations linked to Module 2 exercises;
  - a structured result for Module 8.
- **Report (M9 shell and Speech & Voice tab):** a header, five tabs, metric cards, observations that play the recording from the right moment, a pace chart, recommendations, and every in-between state (processing, failed with Retry, no speech, deleted recording).
- **Retention:** recordings are deleted 14 days after upload by an hourly task, with an R2 lifecycle rule as a backup. Scores, transcripts and reports are kept.

| Check | Result |
| --- | --- |
| Backend tests (pytest) | 1015 passed (627 before Module 4), including database tests on a throwaway Postgres |
| Frontend tests (vitest) | 241 passed (182 before Module 4) |
| Frontend production build | Succeeds; the video library loads only in its worker |
| Mocked browser checks | Upload flow, report flow (65 checks), Module 2 layout (35 combinations) and the new Module 4 layout check (55 combinations) all pass |
| Layout check, 11 Module 4 pages at 1920, 1366, 820 and 390 px and 200% zoom | All 55 pass: no sideways scrolling, cut-off content, targets under 24 px or page errors |
| Live end-to-end runs against the real Supabase, R2 and Modal | Passed in every phase; the latest one ran on 9 December 2026, with nothing left behind (section 8) |
| Live run through the Modal `main` environment | Passed (Phase 8) |
| Live retention check | Passed on 9 December 2026 |
| Model benchmark (10.3) | Done: `turbo` chosen (section 4.3) |
| Accuracy study (10.2) | Tooling and team guide ready; waiting for the 10 recorded clips |
| Database migrations | 5 new, all applied with the Supabase CLI (section 11) |
| Modal spend for the whole module so far | $0.34 of the $5 monthly credit |

Size of the change: 18 existing files modified and about 125 new files (about 15,600 lines, of which about 6,000 are tests and browser checks), plus the specification, mockups, benchmark results and study guide in `docs/module-4/`.

---

## 2. Starting point and agreed decisions

Modules 1 and 2 were finished: sign-in, profile, dashboard, notifications, presentations and the exercise catalogue. `sessions` and `analysis_results` existed from Module 1 but were empty. Module 3 (live practice) is skipped for now, so Module 4 builds its own input, the Upload page. Module 4 was specified in `docs/module-4/MODULE4_SPEC.md` before any code was written and built phase by phase on the branch `module-4`. Each phase ended with passing tests, a live check and a summary, and each commit message was confirmed with the project owner.

Decisions in the specification (section 1):

| Topic | Decision |
| --- | --- |
| Speech recognition | CrisperWhisper in verbatim mode, so fillers, repeats and false starts are kept; model size chosen by a benchmark |
| Where models run | Modal (free plan) in development and deployment; the laptop's RTX A1000 as the fallback; one setting, `ANALYSIS_RUNNER` |
| Video storage | Cloudflare R2, private bucket, presigned links |
| Upload size | Compressed to 720p in the browser (WebCodecs, Mediabunny); 2 to 10 minutes long |
| Audio | The browser extracts a 16 kHz mono WAV and uploads it first; the server needs no ffmpeg |
| Filler safety net | Voiced stretches with no word are marked as possible hesitations (Estimated) |
| FR9.4 rhythm | Replaced by pace consistency (%) |
| Recommendations | Templates, no AI calls; they follow the concise-cues setting and link to Module 2 exercises |
| Retention | 14 days, then the recording is deleted; scores and reports are kept |

Decisions made with the owner during the build:

| Phase | Question | Decision |
| --- | --- | --- |
| 1 | Test clips | The owner added real clips to `backend/samples/` (never committed or uploaded, except to our own Modal account) |
| 1 | R2 bucket settings | Set once with separate admin keys in `scripts/r2_setup.py`; the app and Modal use an object-only key |
| 1 | Speech results | Reuse `analysis_results`' existing columns; add only `scoring_version` |
| 1 | Model | `turbo`, after the timing benchmark and a filler check (section 4.3) |
| 3 | Pad the audio before transcription? | Tested and not kept: it moved word times and dropped words (`docs/module-4/padding-test.md`) |
| 4 | "sort of like", "kind of like" | The "like" counts as an ordinary word |
| 7 | Pauses over 1.5 s always counted as sentence-end pauses (a flaw in spec 6.6) | Fixed in speech-v1.1: only pauses after sentence punctuation count |
| 7 | A score of 99 with no advice next to a 193 wpm section | speech-v1.1 adds a "Slow down in faster sections" recommendation and a stricter fluency ramp |
| 9 | Watchdogs on a shared database | Each run records the environment that sent it; a watchdog touches only its own (section 4.8) |
| 9 | Higher voices | Pitch is tracked up to 600 Hz (speech-v1.2, section 4.6) |
| 9 | Accuracy study | Prepare the tooling and instructions; run it after the team records the clips |
| After 9 | Shortest recording | 2 minutes: shorter talks give too little speech to judge pace, pauses and voice. Checked in the browser and on the server (`too_short`); a talk shown as 2:00 is accepted |

Standing instructions: commit messages are confirmed with the owner first, with no Co-Authored-By line. `.env` is never committed. The Supabase service role key, the R2 keys and the Gemini key stay on the server. Migrations are applied with the Supabase CLI (dry run first) only after the owner agrees. Recordings and saved transcripts of real people are never committed. Modal use is kept low.

---

## 3. Architecture

```
Browser (React 18 + Vite)
  ├── Upload page: checks, WAV extraction, 720p compression (Web Worker)
  │     ├── POST /api/recordings ──► FastAPI: session, presigned PUT links (service role)
  │     ├── PUT audio.wav, video.mp4 ──► Cloudflare R2 (private bucket)
  │     └── POST audio-complete ──► FastAPI: HEAD check, queue run ──► Modal spawn (dev or main)
  │                                                          or the local GPU worker (polls)
  ├── Report page ◄── Supabase database (RLS: own rows) + Realtime (progress, status)
  │     └── playback ──► FastAPI GET playback ──► presigned GET link (1 hour) ──► R2
  └── Dashboard ◄── sessions and analysis_results (Module 1, unchanged queries)

Modal function / local worker  (backend/analysis/, one pipeline)
  claim run ─► download WAV from R2 ─► quality check (Silero VAD) ─► CrisperWhisper turbo
  ─► fillers, repeats, pauses, pace ─► hesitations, pitch, loudness (librosa pYIN)
  ─► score, observations, summary, recommendations ─► transcript + result ─► end run
  (heartbeat every 15 s; progress written through the job functions)

FastAPI background tasks: watchdog (every minute), retention (hourly), health probes
```

**Main design choices:**

1. **Audio first.** The WAV is a few MB and arrives in seconds, so the analysis starts while the video is still compressing. The report needs only the audio. If the video upload fails, playback falls back to the audio file.
2. **The job state lives in the database.** Every change of a run goes through a server-only database function: claim, heartbeat, progress, end, retry, watchdog. Each runs in one transaction with row locks. Two workers can't take the same run, and a run that has been taken back can't write its result. The session's status, progress, score and notification follow from its runs.
3. **One pipeline, two runners.** Modal and the local worker call the same `runner.run_claimed`. Development uses Modal's `dev` environment and deployment uses `main`, so the code tested is the code deployed.
4. **Replay mode keeps Modal use low.** Each transcript can be saved on the laptop and replayed through every later step on the CPU for free. Most of the tuning in phases 4 to 9 cost nothing.
5. **Numbers in one file.** Every threshold and weight is in `backend/analysis/scoring/speech_v2_1.yaml`. Each result stores the version it was scored with, so old reports keep their scores.
6. **No AI text in the feedback.** Observations, the summary and recommendations come from templates filled with the measured values, so they cost no quota and can't invent things.

---

## 4. What was built

### 4.1 Foundations and benchmark (phase 1)

- **Database:** recording, consent and retention columns on `sessions`; the `analysis_module_runs` and `transcripts` tables; and the job functions (section 5).
- **R2:** CORS limited to the app's origins with PUT and GET only; a lifecycle rule that deletes objects after 15 days and abandoned multipart uploads after 1 day. Both were set with `scripts/r2_setup.py` and read back.
- **`backend/analysis/` package:** audio loading, the transcript format, the CrisperWhisper wrapper, the GPU memory sampler, the pipeline step list with its progress values, the job client and the runner.
- **Modal app** `intellispeak-analysis`: built from the pipeline Dockerfile, with the model baked into the image. It has `analyze_session(run_id)`, `analyze_file` (a quick run on a local file, with no database) and `benchmark`. Secrets are separate for `dev` and `main`.
- **Dev tools:** `to_wav` (converts a clip the way the browser will), `replay` (every post-transcription step on the CPU from a saved transcript), `fetch_models` and `filler_check`.

### 4.2 Upload path (phase 2)

- **Upload page (M7):** drop or choose an MP4, MOV or WebM file. The browser checks type, length (2 to 10 minutes) and that there is a sound track. The page then shows a file card, a title taken from the file name, an optional reference script from Module 2 presentations, and the consent box. **Upload & analyze** stays disabled until the title and consent are there.
- **Browser preparation** in a Web Worker:
  - **Audio:** a 16 kHz mono 16-bit WAV, uploaded first.
  - **Video:** a 720p H.264 copy with the index at the start, so it plays before it fully loads. Compression runs in two passes: variable bitrate first, and constant bitrate only if the result is over 110 MiB. A worst-case 10-minute 1080p video came out at 97 MB.
  - **Fallback:** browsers that can't compress may upload originals up to 100 MB.
- **Progress:** one weighted bar across preparing audio, uploading audio, compressing video and uploading video. Once the audio is in, the page says the user can leave, and a pill in the top bar keeps showing the progress on other pages. Cancel deletes the session and its files.
- **Backend checks:** consent, length, the monthly cap, presigned links per file, and a `HEAD` check of each uploaded object (size and type). The server also reads the WAV header, walking its sections rather than assuming 44 bytes. A file that fails is deleted. A fresh video link can be requested, because compression can outlast the 15-minute link.

### 4.3 Transcription and quality check (phase 3)

- **Model benchmark (spec 10.3), on Modal T4s:**

  | Model | Transcribe 6.6 min (s) | Projected 10 min (s) | Peak GPU memory (MiB) | Fillers on the hand-checked clip (22 listed) |
  | --- | --- | --- | --- | --- |
  | medium | 11.5 | 17 | 2,632 | 21 found, 1 missed |
  | turbo | 8.6 | 13 | 2,952 | **22 found, 0 missed** |
  | large | 31.4 | 48 | 4,744 | 21 found, 1 missed |

  All three models are far inside the 3-minute limit. **turbo** was chosen: it was the fastest, the only model with no missed filler, and its words matched `large`'s 96 to 99%. Full tables are in `docs/module-4/benchmark-results.md` and `benchmark-fillers.md`.
- **Quality check (spec 6.3):**
  - Silero VAD (through onnxruntime, so torch isn't needed at run time), speech ratio, signal-to-noise, loudness and clipping.
  - A run stops with `no_speech` or `audio_too_quiet` before any GPU time is spent, isn't retried, and saves a result explaining why.
  - Warnings: `clipped`, `noisy`, `short`. They lower the result's confidence and show as a banner on the report.
- **Transcription:** progress moves from 20% to 58% on an estimate (the model has no progress callback). A phrase the model repeats 4 or more times in a row is cut to one copy; real stutters like "I I I" are kept.
- **Storage:** the transcript, with words, times, probabilities and kinds (word, filler, cut-off), goes into `transcripts` and is readable only by its owner.

### 4.4 Speech metrics (phase 4)

- **Fillers:** "certain" (um, uh and the Urdu matlab, yaani, acha) always count. "Likely" fillers (sentence-start so, well, okay, basically, actually; "like" used as padding; you know, I mean, kind of, sort of) are judged by rules on position and punctuation. They are shown separately as Estimated and weigh half in the score. Totals read like "7 total · 5 certain, 2 likely", with counts per minute.
- **Repeats, false starts and openers:** single and phrase repeats with their times, allowed doubles ("that that", "had had"), cut-off words, and runs of sentences that start with the same word.
- **Pace and pauses:** average pace, speaking rate between pauses, share of time speaking, pause counts split into sentence-end and mid-sentence, long and longest pause, and a pace chart of about 45 s segments with a one-line reading. **Pace consistency** (the FR9.4 replacement) is how evenly the pace holds across the segments.
- **Possible hesitations:** voiced stretches between words with no transcribed word, found with pYIN and labelled Estimated.

### 4.5 Pitch and loudness (phase 5)

- **Pitch:** pYIN tracked only inside the detected speech. It keeps confidently voiced frames and drops tracking jumps of more than an octave from the median. It gives pitch variation in Hz (shown) and pitch range in semitones (scored, so deep and high voices are judged alike).
- **Loudness:** 50 ms steps over speech only. The variation is the spread between the 10th and 90th percentiles, in dB.
- **Data for observations:** pitch range in rolling 45 s windows, and loudness in 20 s windows against the talk's median.
- **Cost:** about 3% of the audio's length on Modal's CPU, so a 10-minute talk adds about 14 s.

### 4.6 Scoring and feedback (phase 6, speech-v1.1, speech-v1.2, speech-v2 and speech-v2.1)

- **Score:** four subscores, combined as 0.30 × pace + 0.35 × fluency + 0.15 × pausing + 0.20 × vocal variety. A subscore that can't be measured is left out and the others are reweighted. With low audio confidence the score is still shown, with a note.
- **Observations:** nine rules (spec 6.11), for example fast sections, strong pauses, hesitation pauses, filler clusters, restarts, flat stretches and quiet stretches. Overlapping ones merge. At most 8 are kept, always including a positive one if there is any, sorted by time. Quotes from the talk read *You said "…"*, so the speaker's own grammar isn't taken for our typo.
- **Summary and strengths:** two sentences starting with the weakest area, and a line each for the two best subscores of 70 or more.
- **Recommendations:**
  - up to 3, one per focus area;
  - each has a short and a long text, and the user's concise-cues setting picks which one shows;
  - each links two Module 2 exercises at the user's level.
- **Overall score:** until Module 8 exists, the session's overall score is the speech score, marked "Speech only".
- **Module 2 coaching:** reads pace, fillers per minute and pause ratio from the latest result, as Module 2 planned.
- **speech-v1.1** (after the Phase 7 live check):
  - pauses and openers use punctuation sentences, so a long mid-sentence pause is no longer praised as a strong pause;
  - the fluency ramp is stricter (6 → 0.5 events a minute, was 8 → 1);
  - "Slow down in faster sections" is a new recommendation;
  - a talk with a notable problem always gets at least one recommendation.

  The 6-minute sample went from 98 to 94.
- **speech-v1.2** (Phase 9): pitch is tracked up to 600 Hz instead of 400 (section 9). No scoring number changed.
- **speech-v2** (after the team recorded the study clips): fluency reaches 0 at 12 events a minute (was 6), full pace marks from 110 wpm (was 120), "Pick up the pace" below 110 wpm, and "Prepare your transitions" from 0.6 long mid-sentence pauses a minute (was 0.3). The weights are unchanged. On the 12 real talks, scores rose by 0 to 18 points, with the order almost unchanged, and the pace and transitions advice fires about half as often.
- **speech-v2.1** (score calibration, section 4.10): full marks are harder to reach in every subscore, so an average talk scores in the 60s and 70s instead of 80 to 90. The weights and the recommendation triggers are unchanged.

### 4.7 Report (phase 7)

- **Report page (`/reports/:id`), laid out like the M9 mockup:**
  - The header has the title, a switcher to the user's other reports, "Uploaded recording · date · duration", the score marked "Speech only" and a status pill.
  - Five tabs work with the arrow keys, Home and End. The chosen tab stays in the URL.
  - Speech & Voice opens first. Overview shows the summary and strengths. The other three tabs say which module adds them.
- **Speech & Voice tab:**
  - the score ring and summary, with an audio-quality banner when there is one;
  - five metric cards, with pace consistency in place of rhythm and possible hesitations under fillers;
  - the observations, each with a play button;
  - the pace chart with the fastest section highlighted, plus a table for screen readers;
  - numbered recommendations with links to their exercises.
- **Playback:** the first play opens the video 2 s before the moment, and the viewing link is renewed before it expires. After retention the play buttons are disabled and the page says why.
- **States:**
  - **Processing:** live progress through Realtime.
  - **Results not available:** the page gives the reason, with Retry while the audio is stored. There is no Retry for "no speech" or "too quiet", because a second run can't change them.
  - **Missing:** "not found".
  - **`/reports`:** opens the newest report.
- **Dashboard:** active analyses, and failed or processing sessions, link to their report.

### 4.8 Deploy readiness (phase 8 and Phase 9 item 1)

- **Monthly cap:** every Modal claim is logged. When the month's count reaches the limit (120 in dev, 150 in main), new uploads and retries get "Analysis is paused until 1 January…". The Upload page warns when 10 or fewer are left.
- **Watchdog** (every minute, `WATCHDOG_ENABLED`):
  - fails runs older than 15 minutes;
  - re-queues a run whose heartbeat stopped, or fails it on its second attempt;
  - re-sends Modal runs still waiting after 2 minutes.

  **Run environments (Phase 9):** each run records the environment that sent it (`dev`, `main` or `local`), and a watchdog only touches runs of its own environment. A laptop on `dev` and the deployed app on `main` can share the one Supabase project without re-sending each other's runs, and the local worker takes only runs queued for it.
- **Claim first:** a Modal container now takes its run before loading the model. A slow cold start therefore no longer looks lost to the watchdog. Pick-up went from about 70 s to about 11 s, and the report from 94 s to 32 s.
- **Health:** `/api/health` checks the database and R2 (cached 30 s) and reports the runner, without exposing keys.
- **Local worker** (`python -m app.worker`): the same pipeline on the laptop GPU. Ctrl+C finishes the current step and puts the run back in the queue.
- **Dockerfiles:** an API image (LibreOffice and `app/` only, non-root) and the pipeline image. Ignore files keep `.env`, recordings and transcripts out of every build.

### 4.9 Hardening (phase 9)

- **Retention task (spec 6.14):** at start-up, then hourly (`RETENTION_ENABLED`). It deletes both R2 files of uploads past `retention_expires_at` and sets `media_status = deleted`, 50 at a time. A file R2 fails to delete leaves the row unmarked, so the next pass retries it. Results, transcripts and reports are kept.
- **Layout check for every Module 4 page** (`npm run check:report-layout`), with the Dashboard's recent-sessions table made readable on phones (section 9).
- **Accuracy study tooling (spec 10.2):**
  - **The team guide** (`docs/module-4/accuracy-study.md`): the recording mix, converting to the app's WAV, labelling in Audacity (`F:` fillers, `R:` repeats, `P` pauses of 0.5 s or more, `START` and `END`), typing the reference text with `{fillers}` in braces, and the manifest.
  - **`python -m analysis.dev.study check`:** finds missing files, the wrong WAV format, unreadable labels and a thin mix.
  - **`modal_app/study_app.py`:** transcribes each clip once with plain Whisper (large-v3-turbo, faster-whisper) and with CrisperWhisper turbo. It is a separate app, never deployed.
  - **`python -m analysis.dev.study compare`:** runs both transcripts through the app's own rules and writes filler precision and recall, pace error (target 5%), longest-pause error (target 0.2 s), repeat and pause recall and word error rate to `docs/module-4/accuracy-study-results.md`. It writes numbers only.
  - **`python -m analysis.dev.weights`:** a weight sensitivity check on the saved transcripts (CPU only): every talk's score and rank under the current weights, equal weights and each weight ±10 points, with Kendall's tau-b. With speech-v2.1 on the 12 talks, tau-b is 0.87 to 1.00 and 7 of the 9 other weight sets move no talk by 2 or more places (speech-v2: 0.88 to 0.94, and 2 of 9). The weights don't decide the order. The one talk that leans on a weight is 2minVideo: its vocal variety is low (18), so it rises from 4th to 1st when vocal variety counts 10 points less. The result is in `accuracy-study-results.md`.

### 4.10 Score calibration (speech-v2.1)

Under speech-v2, average talks scored 80 to 90: most subscores started at or near 100, so the score barely separated an ordinary talk from a strong one. speech-v2.1 moves where each subscore gives full marks, instead of curving the final score, so the subscores, the summary and the strengths stay consistent with the score. The weights (30/35/15/20) and every recommendation trigger are unchanged.

| Subscore | speech-v2 | speech-v2.1 |
| --- | --- | --- |
| Pace band | Full from 110 to 160 wpm, 0 at 80 and 210 | Full from 120 to 160 wpm, 0 at 90 and 200 |
| Pace consistency | 40 → 70% | 50 → 80% |
| Fluency | Full at 1 event a minute or fewer, 0 at 12 | Full at 0.5 or fewer, 0 at 12 |
| Pausing | Up to 30 off below 2 boundary pauses a minute | Up to 40 off below 4 a minute: 100 only with pauses where sentences end |
| Vocal variety | Pitch 2 → 6 semitones, loudness 4 → 10 dB | Pitch 3 → 8 semitones, loudness 5 → 12 dB |

**Anchors, then targets.** The team first named anchor talks from its own judgement: three average, one good and one weak. With the order of the talks kept, at most 2 of the 5 could land in their ranges, because the talk anchored as good ranked last on the measured score and the one anchored as weak ranked above one anchored as average. The anchors reflect things the app doesn't measure, such as content. So the calibration set targets for the scale as a whole instead:

- the median talk scores 60 to 70;
- the best talk scores 85 or more;
- Kendall's tau-b against speech-v2's ranking is 0.9 or more, so the order of the talks is kept.

**Result** on the 12 talks (the 10 study clips and the two sample talks, from the stored metrics, CPU only):

| Target | speech-v2 | speech-v2.1 | |
| --- | --- | --- | --- |
| Median talk 60 to 70 | 86 | 72 | Missed by 2 |
| Best talk 85 or more | 99 | 92 | Met |
| Kendall's tau-b 0.9 or more | | 0.954 | Met; only neighbours swap places |

| Talk | 6minVideo | clip03 | clip05 | 2minVideo | clip02 | clip04 | clip08 | clip09 | clip06 | clip10 | clip07 | clip01 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| speech-v2 | 99 | 94 | 91 | 89 | 89 | 85 | 87 | 73 | 68 | 68 | 62 | 54 |
| speech-v2.1 | 92 | 90 | 86 | 84 | 79 | 75 | 69 | 67 | 61 | 58 | 49 | 47 |

**Why we accepted a median of 72.** Narrowing the full pace band would reach the target (125 to 160 wpm gives a median of 69.5, 130 to 160 gives 67.5). But 5 of the 12 talks speak at 120 to 124 wpm, a normal presentation pace, and they would lose pace marks for it. Keeping 120 to 160 and still reaching the target needed a pitch ramp of 4 → 8 semitones, which would mark voices down harder still. A median 2 points above the range was the smaller cost.

**Effect on the advice.** No trigger value changed, but "Vary your voice" fires when the vocal variety subscore is below 60, and that subscore is now stricter. It now also fires for 3 talks with a pitch range of 4.3 to 5.0 semitones; no talk loses it. For one of them it replaces "Replace fillers", which that talk got only through the fallback used when no trigger fires. One talk lists 1 strength instead of 2.

**Reproducing it** (CPU only; nothing but the code is committed):

- `python -m analysis.dev.calibration measure`: once, from the saved transcripts and the WAVs on the laptop. It stores the talks' metrics next to the transcripts (git-ignored).
- `python -m analysis.dev.calibration`: speech-v2 (its numbers are kept in the tool) against the scoring file. It prints each talk's score, rank and subscores, tau-b, the targets, and the recommendations gained or lost.
- `python -m analysis.dev.calibration_grid`: the search over 1,728 sets of round values. 1,396 keep tau-b at 0.9 or more, and 400 of those also meet the median and best targets; every one of them with the 120 to 160 band uses the 4 → 8 semitone pitch ramp. The chosen set is marked.

Reports scored earlier keep their version and score.

---

## 5. Database changes

Five new migrations in `supabase/migrations/`, applied in filename order with the Supabase CLI:

| Migration | Adds |
| --- | --- |
| `20261212000000_module4_speech.sql` | `sessions`: `duration_seconds` becomes `numeric(7,2)` with a 600 s limit for uploads; consent time and text; audio and video keys and sizes; `media_status`; `retention_expires_at`. New tables `analysis_module_runs` and `transcripts`, plus `analysis_results.scoring_version`. The job functions `start_run`, `claim_next_run`, `claim_run`, `heartbeat_run`, `set_run_progress`, `end_run` and `finish_session_if_complete`. The browser can no longer insert sessions |
| `20261213000000_module4_overall_score.sql` | The session's overall score: Module 8's result when there is one, otherwise the speech score; none for a failed session |
| `20261214000000_module4_retry.sql` | `retry_session_runs`: re-queues a finished session's failed runs while its audio is stored |
| `20261215000000_module4_runner_ops.sql` | `analysis_claims` (insert-only claim log for the monthly cap), `analysis_usage_count`, `watchdog_runs`, `redispatch_queued_runs` and `release_run` (the local worker's Ctrl+C) |
| `20261216000000_module4_run_environment.sql` | `analysis_module_runs.environment` (required, checked format, existing rows set to `dev`); the watchdog, re-send and retry functions take the caller's environment; the local worker claims only `local` runs |

**Security rules, in short:**

- Users can read their own sessions, runs, transcripts and results, and change nothing but a session's title.
- Every job function is `security definer` with an empty search path and can be called only by the backend (`service_role`); the browser roles get "permission denied".
- Status changes are guarded, so a run that was taken back or timed out can't write progress or results.
- The database tests check each of these rules (section 8).

---

## 6. Backend changes (FastAPI)

- **New routes** in `app/api/recording_routes.py`, all requiring a signed-in user and checking that the session is theirs (another user's session gives 404):

  | Route | What it does |
  | --- | --- |
  | `POST /api/recordings` | Creates the session (consent, length, cap) and returns presigned upload links |
  | `POST /api/recordings/{id}/audio-complete` | Checks the WAV, queues the speech run and dispatches it (202) |
  | `POST /api/recordings/{id}/video-link` | A fresh video upload link |
  | `POST /api/recordings/{id}/video-complete` | Checks the video; playback becomes available |
  | `GET /api/recordings/{id}/playback` | A 1-hour viewing link (video, or audio when there's no video); 410 `recording_deleted` after retention |
  | `POST /api/recordings/{id}/retry` | Re-queues failed runs while the audio is stored |
  | `DELETE /api/recordings/{id}` | Deletes the session, its runs, results, transcript and files |
  | `GET /api/analysis/usage` | This month's Modal allowance, for the Upload page |

- **Errors** come back as `{detail, code}`, as in Modules 1 and 2, with the codes in spec 5.3 (for example `consent_required`, `too_long`, `too_short`, `file_too_large`, `audio_invalid`, `video_invalid`, `analysis_busy` with `resets_at`, `recording_deleted`).
- **New services:**
  - `app/services/r2.py`: presigned links, `HEAD` checks and deletion.
  - `recordings.py`: the upload logic.
  - `analysis_dispatch.py`: Modal spawn or local queue.
  - `analysis_watchdog.py`, `retention.py`, `health.py`.
  - The Supabase gateway gained the job, usage and retention calls.
  - `app/worker.py`: the local runner.
- **Pipeline package** `backend/analysis/`: `audio`, `vad`, `quality`, `transcribe`, `transcript`, `fillers`, `pace`, `hesitations`, `voice`, `measure`, `score`, `feedback`, `result`, `pipeline`, `runner`, `jobs`, and `scoring/speech_v2_1.yaml`.
- **Modal apps:** `modal_app/analysis_app.py` (deployed to `dev` and `main`) and `modal_app/study_app.py` (the accuracy study, never deployed).
- **Config:** `ANALYSIS_RUNNER`, `MODAL_ENVIRONMENT`, `MODAL_MONTHLY_RUN_LIMIT`, `RECORDING_RETENTION_DAYS`, `WATCHDOG_ENABLED`, `RETENTION_ENABLED`, the `R2_*` settings and `CRISPER_MODEL` (default `turbo`).
- **New packages:** `boto3` (R2) and `modal` in the backend; CrisperWhisper 2.1.0 (CTranslate2), librosa 1.0.1, soundfile and onnxruntime in the pipeline image only.
- **Logs:** ids, durations, sizes and error codes only; never transcript text or presigned links.
- **Tests:** about 390 new, 1015 in total (section 8).

---

## 7. Frontend changes (React)

| Area | Files |
| --- | --- |
| Pages | `UploadPage`, `ReportPage`, `ReportsIndexPage`; `DashboardPage` updated (report links; the recent-sessions table stacks on phones) |
| Upload components | `UploadDropzone`, `RecordingFileCard`, `ReferenceScriptSelect`, `ConsentField`, `StageProgress`, `UploadIndicator` (the top-bar pill) |
| Report components | `ReportHeader`, `ReportTabs`, `ScoreRing`, `MetricCard`, `QualityBanner`, `ObservationList`, `EvidenceChip`, `PaceChart`, `RecommendationList`, `RecordingPlayer` |
| Media worker | `lib/media/`: checks, WAV extraction and 720p compression with Mediabunny in a Web Worker |
| Logic (with tests) | Upload state machine, file checks, report formatting and states, playback timing, usage messages |
| Styling | `styles/global.css`, extended for the Upload and report pages at all five sizes |
| Tooling | Added `mediabunny`; new browser checks `upload-flow`, `report-flow`, `report-layout`, `live-upload` and `live-report`, with `make-test-videos.py` for synthetic test videos |

---

## 8. Testing and verification

1. **Automated tests:** 1015 backend and 241 frontend tests, all passing. The production build succeeds. The tests never load the speech model: they use hand-built word timelines and generated audio, so the suite runs in minutes.
   - **Database tests** start a throwaway Postgres cluster, apply all migrations and check:
     - two workers claiming at once (each run goes to one);
     - heartbeat expiry, retry then fail, non-retryable failures;
     - the progress guard and `finish_session_if_complete` (complete, partial, failed, exactly one notification);
     - the overall score, retry and the monthly cap;
     - the watchdog per environment (a `dev` watchdog leaves `main` runs alone);
     - the local worker taking only local runs;
     - every RLS and grant rule.
   - **Pipeline tests:**
     - each filler rule with positive and negative examples ("I would like to" is not a filler, "it was, like, huge" is);
     - repeats, pauses and pace on timelines with known gaps;
     - hesitations in generated voiced tones;
     - pitch on generated glides and on speech-like voices from 90 to 350 Hz;
     - loudness steps and the quality gate on silent, quiet, clipped and noisy files;
     - every subscore at its boundaries, every observation and recommendation rule, and the result contract.
   - **API tests:** consent, length and cap checks, presigned links, `HEAD` and WAV checks that delete bad files, playback 410, another user's session (404), the watchdog and retention tasks.
2. **Mocked browser checks** (Edge, Playwright; nothing reaches a real service):
   - **`check:upload`:** refused files; MP4, MOV and WebM converted in Edge (WAV header and length, a 1280×720 H.264 copy); the upload order; leaving mid-upload; Cancel.
   - **`check:report`:** 65 checks, including:
     - the Speech & Voice tab;
     - tabs by keyboard and URL;
     - playback seeking 2 s early;
     - a deleted recording;
     - live progress through a mocked Realtime socket;
     - Retry, not found, `/reports` and the Dashboard links.
   - **`check:layout`:** the Module 2 pages; all 35 combinations still pass.
3. **Layout check for Module 4** (`check:report-layout`):
   - **Pages (11):** the Upload page (empty, file chosen, allowance used up), Speech & Voice, Overview, a coming-soon tab, deleted recording, processing, Retry, no speech, and the Dashboard.
   - **Sizes:** 1920, 1366, 820 and 390 px, and 200% zoom.
   - **Automatic checks:** sideways scrolling, content cut off at the right edge, controls under 24 × 24 px, and page errors.
   - **Result:** all 55 combinations pass, and each screenshot was looked at.
4. **Live end-to-end runs** (real Upload page, Supabase, R2 and Modal `dev`, with a temporary test user deleted afterwards):
   - **Phase 7:** the 6-minute sample, Retry, and playback from two observations.
   - **9 December 2026, `check:live-report` with the 2-minute sample:**
     - the report was ready 55 s after the upload started; the run on Modal took 20.7 s, at the first attempt;
     - score 88 under speech-v1.2;
     - every Speech & Voice section had real values;
     - playback opened 2 s before each observation;
     - Retry worked on a second, tone-only session;
     - the sessions, their R2 files and the test user were all gone afterwards.
5. **Live run through Modal `main`** (Phase 8): a synthetic text-to-speech clip, driven by a second backend. The health check, the 150 limit, upload, progress, the result and the usage count all checked out.
6. **Live retention check** (9 December 2026), with a temporary user and session:
   - the new run was stamped with environment `dev`;
   - after its expiry was moved into the past, one retention pass deleted both R2 files and set `media_status = deleted`;
   - the session's status and result were kept;
   - playback answered 410 `recording_deleted`;
   - a second pass found nothing to do;
   - the session and user were deleted.
7. **Accuracy study tooling:** 11 tests on hand-made labels and transcripts, covering label parsing and mistakes, one-to-one matching, word errors, folder checks, and a results table with no transcript text. The study app was loaded locally but hasn't run on Modal yet.

---

## 9. Problems found and fixed during the work

| Problem | Cause | Fix |
| --- | --- | --- |
| Edge refused to encode the video's sound | Edge on Windows can't encode AAC below 96 kbps | The sound track is 96 kbps (about 2.4 MB more per 10 minutes) |
| Edge refused WebM files | `prefer-hardware` decoding, and VP8 has no hardware decoder | The setting is removed; the browser still uses hardware when it can |
| A busy 10-minute video compressed to 122 MB, over the limit | Edge's encoder ignores the bitrate target on busy video | A second pass at constant bitrate when the first is too big (97 MB) |
| The model sometimes repeated a phrase many times | A known Whisper loop | Runs of 4 or more identical phrases are cut to one copy; real stutters are kept |
| Mid-sentence pauses were praised as strong pauses, and the pausing advice never appeared | Spec 6.6 counted every pause over 1.5 s as a sentence end | speech-v1.1: only pauses after sentence punctuation count |
| Score 99 with no advice next to a 193 wpm section | The fluency ramp was lenient and no recommendation covered a fast middle section | speech-v1.1: stricter ramp and "Slow down in faster sections" |
| Observation quotes looked like our typos | The speaker's own grammar was quoted bare | Quotes read *You said "…"* |
| A slow Modal cold start could be sent twice | The container loaded the model before taking the run, so a 2-minute start looked lost | The run is claimed first; pick-up went from about 70 s to about 11 s |
| A laptop's watchdog could re-send the deployed app's runs (and the other way round) | One database serves both, and each backend runs a watchdog | Each run records its environment; watchdogs and the local worker touch only their own |
| Higher voices read as flatter than they were | pYIN's 400 Hz ceiling cut off rises: a 272 Hz speaker lost 10.8% of voiced frames (range 7.1 instead of 9.4 semitones); a synthetic 350 Hz voice read 4.0 instead of 4.9 | speech-v1.2 tracks up to 600 Hz; tested on voices from 90 to 350 Hz; no extra time |
| Vocal variety "not measured" on a synthetic test clip | The Windows text-to-speech voice is barely voiced to pYIN (median voicing probability 0.02), not a gap in the app; synthetic 90 Hz and real voices are tracked | None needed; real recordings are used for checks |
| The Dashboard's recent-sessions table was cut off at 390 px and 200% zoom | Module 1's table scrolled inside its card and hid the score and action | On narrow screens each session is a stacked card with a labelled score; found by the new layout check |
| The Retry button failed on the live project | The retry migration wasn't applied yet | Applied with the CLI after a dry run |
| A health test could reach the real R2 | It used the real settings | The probe is stubbed in tests |

---

## 10. Deviations from the SRS and mockups

| SRS item or mockup | Deviation | Reason |
| --- | --- | --- |
| FR9.4 "speaking rhythm in BPM" | Replaced by pace consistency (%) | Speech has no musical beat; consistency is measurable and actionable. Agreed with the owner |
| SI-5.1 "OpenAI Whisper" | CrisperWhisper turbo, a fine-tuned Whisper | Standard Whisper drops filler words (the SRS's own reference \[8\]); the accuracy study measures the difference |
| FR7.1, FR7.2 "up to 100 MB" and FR15.1 "up to 500 MB" | Larger originals accepted when the browser compresses them to under 110 MiB; length limits of 2 to 10 minutes added | Phone videos are often hundreds of MB; compression keeps uploads small and storage free |
| FR8.3 Download Report | Moved to Module 9 | The downloadable report needs every category |
| FR8.1 overall score | Shows the speech score, marked "Speech only", until Module 8 | The other modules don't exist yet |
| Module 10 FE-1 and FE-2 (upload) | Built here, speech only | Module 4 needs an input while Module 3 is skipped |
| M7 mockup | More detailed progress (four stages, one bar), "you can leave this page" and a top-bar pill | Analysis starts before the video finishes |
| M9 mockup | Filler split into certain and likely; possible hesitations under fillers; a quality banner; Retry and deleted-recording states | Honest labelling of estimates, and states the mockup doesn't show |
| Spec 4.1 `sessions.source` and `analysis_status` | Mapped onto the existing `session_type = 'upload'` and `status` | The Dashboard keeps working unchanged |
| Spec 7.2 `modal_app/analysis.py` | Named `analysis_app.py` | The old name would shadow the `analysis` package inside Modal |

---

## 11. Supabase, R2 and Modal setup status

| Step | Status |
| --- | --- |
| Migrations `20261212` to `20261216` | Applied with the Supabase CLI after dry runs; history matches the local files; browser roles can't call any job function |
| R2 bucket `intellispeak-recordings` | Private; CORS and the 15-day lifecycle rule set and read back; the admin token can be deleted |
| R2 object-only key in `.env` | Set; used by the backend, retention and Modal |
| Modal `dev` and `main` | `intellispeak-analysis` deployed in both with the speech-v1.2 code; secrets `intellispeak-supabase` and `intellispeak-r2` in each |
| Monthly cap | 120 runs in `dev`, 150 in `main` (`MODAL_MONTHLY_RUN_LIMIT` overrides) |
| `WATCHDOG_ENABLED`, `RETENTION_ENABLED` | On by default; turn either off on a machine that shouldn't run it |
| Local GPU worker | Code ready; the laptop needs PyTorch's CUDA build, CrisperWhisper with transformers and a current NVIDIA driver (README) |
| Docker images | Dockerfiles ready; not built, because Docker isn't installed on the development laptop |
| Accuracy study | Waiting for the team's 10 clips (`docs/module-4/accuracy-study.md`) |

Full instructions are in the README under **Setup**, Module 4 sections.

---

## 12. Known limitations and next steps

**Limitations**

- **Accuracy not yet measured:** speech-v2.1's thresholds were set on the team's 10 clips and the two sample talks, but before hand labelling, and 12 talks is a small set. The labelled study may adjust them again.
- **Rule-based likely fillers:** "like", "so" and similar words are judged by position and punctuation, not meaning. They are labelled Estimated and weigh half; mid-sentence ones without a pause are missed by design.
- **English only:** Urdu fillers are counted, but Urdu speech isn't transcribed reliably.
- **Pitch and loudness depend on the microphone and room;** the quality banner flags poor audio but can't fix it.
- **Local fallback untested on the RTX A1000:** `large` peaked at 4.7 GB on the T4, and turbo at 3.0 GB, so turbo should fit in 6 GB.
- **One recording through both runners** (spec 10.5): waits for the local GPU setup.
- **Benchmark length:** the long benchmark clip was 6.6 minutes, so the 10-minute times are projections. Even `large` projects to under a minute.
- **Cold starts:** most of a run's GPU cost is container start-up (a run bills about 70 to 110 GPU seconds for 10 to 40 s of work), about $0.01 to $0.02 per analysis.
- **Shared project:** one Supabase project and one R2 bucket serve development and deployment. Run environments keep their jobs apart, but dev data sits beside real data.
- **CrisperWhisper's licence** allows non-commercial research use only, which is fine for the FYP.

**Next steps**

1. The team records and labels the 10 clips (`docs/module-4/accuracy-study.md`). Then run `study check`, a one-clip trial of `study_app.py`, the full run (about 3 GPU minutes) and `study compare`, and add the results table to this report.
2. Tune the thresholds again if the labelled study calls for it, and publish them as the next version.
3. Set up the local GPU worker and run one recording through it and through Modal, comparing the results (spec 10.5).
4. Open a pull request from `module-4` into `main`.
5. Begin the next module. Modules 5 to 8 plug into the same job system: one more row in `analysis_module_runs` per module, and their own tab on the report.

**Housekeeping:** browser-check screenshots are written to `frontend/e2e/screenshots/` (ignored by git). Saved transcripts (`backend/analysis/dev/transcripts/`) and recordings (`backend/samples/`) are git-ignored and stay on the laptop.
