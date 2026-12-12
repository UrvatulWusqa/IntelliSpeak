# IntelliSpeak Module 4 Implementation Spec

Version of 7 December 2026

## 1. Overview

Module 4 turns a recorded presentation into a timestamped verbatim transcript, speech and vocal metrics, a speech score out of 100, timestamped observations and coaching recommendations, shown in the Speech & Voice tab (M9). It also builds the analysis job system that Modules 5 to 8 will plug into. Input comes from a new Upload Recording page (M7); live practice (Module 3) is skipped for now and will reuse the same pipeline.

### Scope

| Part | SRS items | What ships |
| --- | --- | --- |
| Input | Module 10 FE-1 (part), FR7.1 to FR7.5, E1 | Upload Recording page: browser checks, compression to 720p, audio extraction, upload to Cloudflare R2. Speech analysis only |
| Job system | FR15.5, FR15.6, FR15.8, FR15.9, E4, E5, E8 | Analysis jobs with one run per module, retries, progress, notifications. Built once for every analysis module |
| Speech analysis | Module 4 FE-1 to FE-7, SI-5 | Verbatim transcription, fillers, repeats, hesitations, pauses, pace, pace consistency, pitch and loudness variation, scoring, observations, recommendations, structured result for Module 8 |
| Report | FR8.1 to FR8.4 (shell only), FR9.1 to FR9.8, E23 | Report page header and tabs, a complete Speech & Voice tab with playback from each observation |
| Retention | FR15.11, E11 | Recordings deleted after 14 days; scores and reports kept |

Not in this module: video analysis (Modules 5 and 6), content analysis (Module 7), the multimodal overall score (Module 8), and the Overview tab's mixed feedback (Module 9).

### Decisions made

| Topic | Decision |
| --- | --- |
| Speech recognition | **CrisperWhisper** (a Whisper fine-tune) in verbatim mode, so fillers, repetitions and false starts are kept, with word timestamps. Model size chosen by a timing test (`medium`, `turbo`, `large`) |
| Where models run | **Modal (free plan)** for both development and deployment, so the code tested is the code deployed and no Windows GPU setup is needed. The laptop's NVIDIA RTX A1000 (6 GB) is the fallback when the monthly credit runs out. One setting, `ANALYSIS_RUNNER=local` or `modal`, runs the same pipeline code |
| Video storage | **Cloudflare R2** (free up to 10 GB, no playback charges), private bucket, presigned upload and viewing links |
| Upload size | Browser compresses to 720p H.264 at 1 to 1.5 Mbps with WebCodecs (Mediabunny); length **2 to 10 minutes** |
| Audio | The browser also extracts 16 kHz mono WAV and uploads it first, so analysis starts before the video finishes and the server needs no ffmpeg |
| Filler safety net | An acoustic check marks voiced stretches with no transcribed word as possible hesitations (Estimated) |
| FR9.4 rhythm | **Replaced by pace consistency** (how evenly the pace holds across the talk), shown as a percentage. Recorded as an SRS deviation |
| Recommendations | Template-based, no Gemini calls; they follow the concise-cues preference and link to Module 2 exercises |
| Retention | Recordings deleted after 14 days by an R2 lifecycle rule and a database clean-up |

### Depends on

- Module 1: auth, `profiles`, `sessions` (with `progress`, `progress_label`, `report_completed_at`), `analysis_results`, `notifications`, Realtime, cooldown.
- Module 2: presentations (the optional reference script on upload, FR7.3) and the exercise catalogue (linked from recommendations).

## 2. Functional requirements

Module 4 requirements use FR4.x, like Module 2's FR2.x. The SRS column links each one to the module features (FE), the screen requirements (FR7, FR8, FR9) and the backend events (FR15).

### 2.1 Upload Recording (M7)

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.1.1 | Choose a video | Drag and drop or browse; MP4, MOV or WebM; length 2 to 10 minutes, read from the file before any processing | FR7.1 |
| FR4.1.2 | Reject invalid files | Clear message for: wrong format, over 10 minutes, under 2 minutes, no audio track, unreadable file, or (when compression isn't available) over 100 MB | FR7.2 |
| FR4.1.3 | Name the recording | Title field, prefilled from the file name, 1 to 120 characters | FR8.1 |
| FR4.1.4 | Reference script | Optional dropdown of the user's Module 2 presentations; default "No reference script". Saved on the session for Module 7 | FR7.3 |
| FR4.1.5 | Consent and privacy | Notice that only the user can see the recording and that it's deleted after 14 days; a required consent tick before upload | FR7.4, FR15.3 |
| FR4.1.6 | Prepare in the browser | Extract 16 kHz mono WAV, then compress the video to 720p H.264 (about 1.2 Mbps), with one progress bar showing "Preparing", "Uploading audio", "Uploading video". Without WebCodecs, upload the original if it's 100 MB or less | FR7.5 |
| FR4.1.7 | Upload and analyse | Upload & analyze is disabled until a valid file, title and consent are present. Audio uploads first and the analysis job starts as soon as it arrives | FR7.5, E1 |
| FR4.1.8 | Leave while it runs | After the audio has uploaded, the user can leave; the video upload must finish in that tab (a warning shows if they close it early). Progress shows in Active analysis on the Dashboard | FR7.6, FR2.11 |
| FR4.1.9 | Cancel | Cancel stops any upload in progress, deletes uploaded parts and returns to the previous page | FR7.7 |

### 2.2 Analysis jobs

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.2.1 | Create a job | Each upload creates one session and one module run per analysis module; Module 4 creates only the speech run; others are added by their modules | FR15.1, E1 |
| FR4.2.2 | Show progress | `sessions.progress` and `progress_label` update at each step (section 6.1) and reach the Dashboard live | FR15.6, FR2.11 |
| FR4.2.3 | Retry, then mark missing | A failed run is retried once automatically; a second failure marks it failed and the report shows "Speech results unavailable" | FR15.6, E5 |
| FR4.2.4 | Finish | When every run is done or failed, the session gets `report_completed_at`, status Report ready (or Partial results) and a notification | FR15.8, E7 |
| FR4.2.5 | Failed job | If no module produced results, the session is Failed, the user is notified and can submit the same recording again while it's stored | FR15.9, E8 |

### 2.3 Transcription

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.3.1 | Verbatim transcript | Every spoken word, including fillers (um, uh), repetitions and cut-off words, is kept | FE-1 |
| FR4.3.2 | Word timestamps | Each word has a start and end time in seconds, matching the recording | FE-2, FR15.5 |
| FR4.3.3 | Stored transcript | Saved per session for speech and content analysis | FR15.5, E4 |
| FR4.3.4 | Failure handling | No speech or failed transcription marks speech results unavailable; other modules continue | E4 |

### 2.4 Speech metrics

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.4.1 | Pace | Average words per minute over speaking time (6.6) | FE-4, FR9.3 |
| FR4.4.2 | Pace chart | Words per minute in 12 equal time segments; fastest segment marked; one-line reading | FR9.7 |
| FR4.4.3 | Pace consistency | A percentage showing how evenly pace holds across segments (6.9) | FE-4, FR9.4 (changed) |
| FR4.4.4 | Filler words | Total and per-word counts from a predefined list, with context rules for words like "like" and "so" (6.5) | FE-3, FR9.3 |
| FR4.4.5 | Repeated words and false starts | Counted and timestamped | FE-3 |
| FR4.4.6 | Hesitations | Voiced stretches with no transcribed word, labelled Estimated (6.7) | FE-3 |
| FR4.4.7 | Pauses | Count of pauses of 0.5 s or more, long pauses over 2 s, and the longest pause | FE-3, FE-4, FR9.3 |
| FR4.4.8 | Speech continuity | Share of the talk spent speaking | FE-4 |
| FR4.4.9 | Pitch variation | Standard deviation of pitch in Hz, plus range in semitones for scoring | FE-5, FR9.4 |
| FR4.4.10 | Loudness variation | Variation of loudness in dB | FE-5 |
| FR4.4.11 | Evidence labels | Every metric shown is labelled Measured or Estimated | FR9.2 |

### 2.5 Score, observations and recommendations

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.5.1 | Speech score | 0 to 100 from four weighted subscores (6.10); weights and thresholds in config; scoring version stored | FE-6, FR9.1 |
| FR4.5.2 | Summary | One or two template sentences on pace, vocal variation and fluency | FR9.1 |
| FR4.5.3 | Observations | Up to 8 timestamped observations from fixed rules (6.11), sorted by time, each with type and severity | FR9.5 |
| FR4.5.4 | Recommendations | Up to 3 numbered, actionable recommendations from templates; short wording when concise cues is on; each links to matching Module 2 exercises | FR9.8, FR14.5 |
| FR4.5.5 | Result for Module 8 | One structured speech result (6.13) with metrics, subscores, score, observations, recommendations and quality flags | FE-7, SI-5.3 |
| FR4.5.6 | Quality warnings | Recordings that are too quiet, too short (under 30 s of speech) or mostly silent produce a warning on the report and lower confidence | OE-7, CON-5 |

### 2.6 Report (M8 shell, M9)

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.6.1 | Report header | Title, session type (Uploaded recording), date and duration; dropdown of the user's sessions with results | FR8.1 |
| FR4.6.2 | Score and status | Until Module 8 exists, shows the speech score labelled "Speech only" and status Complete, Partial results or Failed | FR8.2 |
| FR4.6.3 | Tabs | Overview, Speech & Voice, Body Language, Facial Engagement, Content & Script. Speech & Voice opens by default for now; unbuilt tabs show which module adds them | FR8.4 |
| FR4.6.4 | Speech & Voice tab | Score and summary, key metrics with labels, observations, pace chart and recommendations, as in M9 with pace consistency in place of rhythm | FR9.1 to FR9.8 |
| FR4.6.5 | Playback | Each observation's play control opens the video at that time; disabled with a note when the recording has been deleted | FR9.6, E23 |
| FR4.6.6 | Download | Deferred to Module 9's report generation | FR8.3 |

### 2.7 Retention

| ID | Requirement | Acceptance | SRS |
| --- | --- | --- | --- |
| FR4.7.1 | Delete old recordings | Video and audio are deleted 14 days after upload (configurable); scores, transcript and report stay | FR15.11, E11 |
| FR4.7.2 | Playback after deletion | Play controls are disabled and the report says the recording was removed | FR15.11 |
| FR4.7.3 | Delete on request | Deleting a session deletes its files from R2 straight away | SEC-2 |

## 3. Architecture

The browser prepares the media and uploads it straight to R2; the backend only issues links, checks uploads and starts jobs; the runner does all analysis and writes results to Supabase itself.

![Module 4 architecture](diagrams/architecture.png)

1. The browser asks `POST /api/recordings` for a session and two upload links.
2. It uploads the 16 kHz WAV first and confirms it; the backend checks the file and queues (local) or spawns (Modal) the speech run.
3. The runner downloads the audio, runs the pipeline (section 6), and writes progress, the transcript and the result to Supabase.
4. Realtime carries progress to the Dashboard and the report; meanwhile the browser finishes uploading the video, which is used for playback now and for Modules 5 and 6 later.

**New code:** `app/api/recording_routes.py`, `app/services/r2.py` (presigned links, `HEAD` checks, deletion), `app/services/jobs.py` (dispatch, watchdog, retention), `app/worker.py` (local runner), `analysis/` (the pipeline package), `modal_app/analysis.py` (Modal runner), and on the frontend `UploadPage`, `ReportPage` and the media worker.

## 4. Data model

One migration, `module4_speech.sql`, extends `sessions`, adds 2 tables and 3 functions, and stores the speech result in the existing `analysis_results` table. Media files live in R2, not Supabase. **Before writing it, inspect the live `sessions` and `analysis_results` tables** (columns, status values, constraints, the Dashboard queries that read them) and extend them rather than duplicating anything Module 1 already has.

### 4.1 sessions (new columns)

| Column | Type | Rule |
| --- | --- | --- |
| source | text | upload or practice; uploads use upload |
| duration\_s | numeric(7,2) | length of the recording, from the audio file; at most 600 for uploads |
| recording\_consent | boolean | must be true before any upload link is issued |
| audio\_key, video\_key | text | R2 object keys `{user_id}/{session_id}/audio.wav` and `video.mp4` (or the original extension); server only |
| audio\_bytes, video\_bytes | bigint | checked after upload; server only |
| media\_status | text | pending, audio\_ready, ready, deleted; server only |
| retention\_expires\_at | timestamptz | upload time + `RECORDING_RETENTION_DAYS` (14); server only |
| analysis\_status | text | queued, processing, complete, partial, failed; server only. Map onto Module 1's existing status values if they already cover this |

`presentation_id` (the reference script) was added by Module 2.

### 4.2 analysis\_module\_runs

One row per session per analysis module. Every later module adds its own rows here, so the job system is built once.

| Column | Type | Rule |
| --- | --- | --- |
| id | uuid pk |  |
| session\_id, user\_id | uuid | cascade with the session |
| module | text | speech, body, face, content; unique per session |
| status | text | queued, running, done, failed, skipped |
| attempts | smallint | starts at 0; `MAX_ATTEMPTS = 2` |
| runner | text | local or modal, recorded when claimed |
| claimed\_at, heartbeat\_at, started\_at, finished\_at | timestamptz | heartbeat every 15 s while running |
| error\_code | text | see section 5.3 |
| metrics\_ms | jsonb | time spent per step, for the benchmark and the report |

### 4.3 transcripts

| Column | Type | Rule |
| --- | --- | --- |
| session\_id | uuid pk | one transcript per session; cascade |
| user\_id | uuid |  |
| model, model\_version | text | for example `crisperwhisper-medium`, `2.0.x` |
| language | text | en |
| duration\_s | numeric(7,2) |  |
| text | text | the full verbatim transcript |
| words | jsonb | `[{w, s, e, p, kind}]`: word, start and end seconds, model confidence, kind = word, filler, repeat, cutoff |
| segments | jsonb | sentence-like segments `[{s, e, text}]` from the model's punctuation |
| created\_at | timestamptz |  |

About 1,500 words for a 10-minute talk, roughly 100 KB of JSON: fine in one row.

### 4.4 analysis\_results (speech)

One row per session and module with: `module = 'speech'`, `score` (0 to 100, nullable when unavailable), `status` (ok, unavailable), `scoring_version`, `result` jsonb (the full contract in 6.13), `created_at`. Add whichever of these columns Module 1's table lacks.

### 4.5 Access rules

| Table | Browser can | Server only |
| --- | --- | --- |
| sessions | select own; update `title` | insert (via `POST /api/recordings`), all media, status and retention columns |
| analysis\_module\_runs | select own (status for progress UI) | everything else |
| transcripts | select own | insert, update |
| analysis\_results | select own | insert, update |

### 4.6 Functions

- `claim_next_run(p_runner text, p_modules text[]) returns analysis_module_runs`: picks the oldest queued run whose session has `media_status` audio\_ready or ready, using `for update skip locked`, sets running, increments attempts and returns it. Service role only.
- `heartbeat_run(p_id uuid)`: updates `heartbeat_at`.
- `finish_session_if_complete(p_session uuid)`: when no run is queued or running, sets `analysis_status` (complete, partial or failed), `report_completed_at` and inserts the notification. Called after every run ends; idempotent.

Added in Phase 8 (migration `20261215000000_module4_runner_ops.sql`), all service role only:

- `analysis_claims (id, runner, run_id, claimed_at)`: one row per claim, written by `start_run` (used by both claim functions). The monthly cap (6.1) counts this month's `modal` rows with `analysis_usage_count(p_runner)`. Insert-only, with no foreign key: two runners claiming at once never wait on a shared counter row, and deleting a session can't lower the count. Every claim counts, retries included, because each one uses GPU time.
- `watchdog_runs(p_environment, p_stale_s, p_timeout_s) returns (run_id, action)`: the timeout and stale-heartbeat rules of 7.3 in one call, for one environment's runs; actions are `timed_out`, `requeued` or `failed`.
- `redispatch_queued_runs(p_environment, p_older_s, p_limit) returns setof uuid`: queued runs (media ready) unchanged for `p_older_s`; moves their `updated_at` on, so each is handed out at most once per period.
- `release_run(p_id) returns boolean`: the local worker's Ctrl+C; a running run goes back to the queue without using up an attempt, and its session back to 5% "Waiting to start".

Realtime is already on `sessions` from Module 1, which carries progress to the Dashboard and the upload page.

## 5. Backend API

New routes live in `app/api/recording_routes.py` under `/api/recordings`, use the existing JWT dependency and the `{detail, code}` error format. Results are read by the browser straight from Supabase under RLS; the backend handles anything involving R2, job creation or server-owned fields.

### 5.1 Endpoints

| Method and path | Body | Success | Notes |
| --- | --- | --- | --- |
| `POST /recordings` | `{title, presentation_id?, duration_s, consent: true, video_mime, compressed: bool}` | 201 `{session_id, audio_upload, video_upload}` | Checks consent, duration ≤ 600 s, the monthly analysis cap (6.1) and that `presentation_id` belongs to the user. Creates the session (`media_status = pending`). Each upload object is `{url, method: "PUT", headers, expires_at}`: an R2 presigned PUT valid for 15 minutes, locked to the object key and content type |
| `POST /recordings/{id}/audio-complete` | none | 202 `{analysis_status: "queued"}` | Checks the audio object (5.2), sets `media_status = audio_ready`, creates the speech run and hands it to the runner (section 7) |
| `POST /recordings/{id}/video-complete` | none | 200 | Checks the video object (5.2) and sets `media_status = ready` |
| `GET /recordings/{id}/playback` | none | 200 `{url, expires_at, kind: "video" or "audio"}` | Presigned GET valid for 1 hour; video if stored, else audio; 410 `recording_deleted` after retention |
| `POST /recordings/{id}/retry` | none | 202 | Re-queues failed runs; only while the audio is still stored |
| `DELETE /recordings/{id}` | none | 204 | Cancel or delete: removes both R2 objects, then the session (cascading to runs, transcript and results) |
| `GET /analysis/usage` | none | 200 `{runner, used, limit, resets_at}` | This month's analyses against the cap, for the upload page. With the local runner, `limit` and `resets_at` are null (no cap) |

### 5.2 Checking uploads

Presigned links can't enforce a size, so the backend checks every object after upload with an R2 `HEAD` request, and deletes it on failure:

- **Audio:** exists; content type `audio/wav`; size at most 20 MB (10 minutes of 16 kHz 16-bit mono is 19.2 MB). A ranged `GET` of the first 44 bytes confirms a RIFF/WAVE header with 1 channel, 16,000 Hz and 16 bits; duration from the data size must be within 2 seconds of `duration_s`, at most 600 s and at least 117.5 s (the 2-minute minimum less the 0.5 s rounding allowance and the 2 s tolerance). `POST /recordings` refuses a `duration_s` under 119.5 s, so a talk the page shows as 2:00 is taken.
- **Video:** exists; content type one of `video/mp4`, `video/quicktime`, `video/webm`; size at most 110 MB when compressed, or 100 MB for an uncompressed fallback (FR7.2).

### 5.3 Error codes

| Code | HTTP | When | Message shown |
| --- | --- | --- | --- |
| validation\_error | 422 | Body fails validation | Field-level messages |
| consent\_required | 422 | Consent missing | "Please confirm you agree to the recording being stored for analysis." |
| too\_long | 422 | Over 10 minutes | "Recordings can be up to 10 minutes. Trim the video and try again." |
| too\_short | 422 | Under 2 minutes (added 12 December 2026, the owner's decision) | "Recordings need to be at least 2 minutes long, so there's enough speech to analyse." |
| file\_too\_large | 413 | Object over its limit | "This file is too large. Try compressing it first." |
| upload\_missing | 409 | Complete called but no object found | "The upload didn't finish. Please try again." |
| audio\_invalid | 422 | Wrong WAV format or duration mismatch | "We couldn't read the audio from this video." |
| analysis\_busy | 429 | Monthly analysis cap reached | "Analysis is paused until {date}, when the monthly allowance resets." |
| storage\_unavailable | 503 | R2 error | "Uploads are unavailable right now. Try again in a minute." |
| recording\_deleted | 410 | Playback after retention | "This recording was deleted after 14 days. Your scores and report are kept." |
| not\_found | 404 | Missing or another user's | "We couldn't find that recording." |
| invalid\_state | 409 | Action not allowed now | "This can't be done right now." |

Pipeline errors stored on `analysis_module_runs.error_code`: `no_speech`, `audio_too_quiet`, `transcription_failed`, `model_unavailable`, `timeout`, `internal_error`.

## 6. Analysis pipeline

The pipeline is one Python package, `analysis/`, with no web framework in it, so the local worker and Modal run identical code (section 7). Each step below is a pure function with its own unit tests; only the runner touches R2 and Supabase.

### 6.1 Job flow and progress

| Progress | Label shown | Step |
| --- | --- | --- |
| 5 | Waiting to start | Run queued |
| 10 | Preparing audio | Download WAV from R2, load as 16 kHz mono float |
| 15 | Checking audio quality | 6.3 |
| 20 to 60 | Transcribing speech | 6.4; progress moves with transcribed time |
| 65 | Measuring pace and pauses | 6.5, 6.6, 6.7 |
| 75 | Analysing your voice | 6.8 |
| 85 | Scoring | 6.9 to 6.12 |
| 95 | Saving results | Transcript and result written; `finish_session_if_complete` |
| 100 | Report ready | Session finished |

- **Time limits:** a run times out after 15 minutes. A run whose heartbeat is older than 2 minutes is put back in the queue if it has attempts left, otherwise marked failed.
- **Monthly cap (Modal only):** `MODAL_MONTHLY_RUN_LIMIT` (default 120 in the `dev` environment and 150 in `main`, adjusted once real GPU time per run is measured) counts runs claimed by Modal this calendar month (UTC), from `analysis_claims` (4.6). When it's reached, new uploads and retries get `analysis_busy` (429, with `resets_at`, midnight UTC on the 1st, and `Retry-After`). If the count can't be read, the upload goes ahead and the failure is logged. The Upload page reads `GET /analysis/usage`: a note when 10 or fewer are left, and Upload & analyze disabled when none are. The local runner has no cap.

### 6.2 Browser preparation (Upload page)

Uses **Mediabunny** on top of WebCodecs; files are streamed, never loaded whole into memory.

1. **Read the file:** container, duration, tracks. Refuse over 600 s or with no audio track.
2. **Audio first:** decode the audio track, mix to mono, resample to 16 kHz (`OfflineAudioContext`), write 16-bit PCM WAV. Levels are not normalised, because loudness is measured later.
3. **Video:** convert to MP4, H.264, longest side 1280 px (720p for landscape, keeping the aspect ratio, even dimensions), at most 30 fps, about 1.2 Mbps, with an AAC 64 kbps audio track for playback. Hardware encoding preferred.
4. **Fallback:** if `VideoEncoder` can't encode H.264, upload the original when it's 100 MB or less; otherwise ask the user to use Chrome or Edge, or to compress the video first.
5. **Upload:** `XMLHttpRequest` PUT to the presigned links (for progress events), audio then video, each retried once on a network error; call the matching `*-complete` endpoint after each.

### 6.3 Audio loading and quality check

Load with `soundfile`, then measure:

| Measure | How | Rule |
| --- | --- | --- |
| Speech regions | Silero VAD, 30 ms frames | Less than 10% speech, or under 5 s of speech in total: error `no_speech` (results unavailable) |
| Loudness | RMS of speech frames, dBFS | Below −45 dBFS: error `audio_too_quiet` |
| Clipping | Share of samples with \|x\| > 0.99 | Over 1%: warning `clipped` |
| Noise | SNR = median speech-frame energy vs 20th percentile of non-speech frames, dB | Below 10 dB: warning `noisy` |
| Length | Speech time | Under 30 s: warning `short` |

`quality.confidence` is high with no warnings, medium with one, low with two or more. Warnings appear on the report with a tip ("Record in a quieter room").

### 6.4 Transcription (CrisperWhisper)

- **Call:** CrisperWhisper 2.x, `mode="verbatim"`, `language="en"`, `word_timestamps=True`, fp16 on GPU. Model from `CRISPER_MODEL` (`medium` by default until the benchmark in 10.3 decides). Long audio is handled by the library's own continuation.
- **Output handling:**
  - Each word becomes `{w, s, e, p}` with display text kept.
  - Bracketed fillers (`[um]`, `[uh]`) are words with `kind = filler`.
  - Other bracketed events (`[laughter]`, `[cough]`) are kept as events but are not words.
  - Words ending in a hyphen (`th-`) get `kind = cutoff`.
- **Clean-up:** drop words that start after the end of the audio; collapse a phrase repeated 4 or more times in a row (a known Whisper loop) and log a warning.
- **Sentences:** split only on the model's sentence punctuation (`.`, `?`, `!`). Boundary pauses (6.6), openers and the repeated-opener rule (6.11) use sentences, so a long pause in the middle of a sentence stays mid-sentence.
- **Segments:** sentences, also split at any gap of 1.5 s or more; used for sentence-start fillers (6.5) and the stored transcript segments.
- Store the transcript (4.3) before any metric is computed, so it survives a later failure.

### 6.5 Fillers, repeats and false starts

Tokens are matched in lower case without punctuation. Commas and segment boundaries come from the model's punctuation; "pause" means a gap of at least 0.3 s.

| Group | Words | Counted when | Label |
| --- | --- | --- | --- |
| Definite fillers | um, uh, umm, uhh, er, erm, ah, hmm, mm (bracketed or plain) | Always | Measured |
| Urdu fillers | matlab, yaani / yani, acha / achha | Always (an English talk is assumed) | Measured |
| Sentence-start fillers | so, well, okay / ok, right, basically, actually | First token of a segment **and** followed by a comma or pause | Estimated |
| "Like" | like | A comma or pause on at least one side **and** the previous word isn't would, I'd, you'd, we'd, they'd, feel(s), felt, look(s), looked, seem(s), just | Estimated |
| Phrase fillers | you know, I mean, kind of, sort of | A comma or pause on at least one side **and** not followed by that, what, how, why, if | Estimated |

- **Totals:** definite + contextual, shown as "7 filler words (5 certain, 2 likely)". Also per minute of speaking span and per word.
- **Repeats:** the same word twice in a row (fillers excluded; allowed doubles: "that that", "had had"), and a 2- or 3-word phrase repeated immediately ("I think I think"). Each counts once.
- **False starts:** cutoff tokens.
- **Openers:** the first non-filler word of each sentence (6.4: punctuation only, not gap-split segments), used by the repeated-opener rule (6.11).

### 6.6 Pace, pauses and continuity

**Content words** are tokens of kind word or repeat; fillers, events and cutoffs are excluded.

| Metric | Formula | Label |
| --- | --- | --- |
| Speaking span T | end of last token − start of first token | Measured |
| Average pace | content words ÷ T × 60 | Measured |
| Pauses | gaps between consecutive tokens (fillers included) of 0.5 s or more | Measured |
| Long pauses | gaps over 2.0 s (as FR5.8) | Measured |
| Longest pause | largest gap inside T | Measured |
| Boundary vs mid-sentence | a pause is a boundary pause only when the previous token ends with `.`, `?` or `!`; every other pause, however long, is mid-sentence | Measured |
| Articulation rate | content words ÷ (T − sum of gaps ≥ 0.25 s) × 60 | Measured |
| Speech continuity | (T − sum of pauses) ÷ T, as a percentage | Measured |

**Pace chart:** N = min(12, max(3, floor(T / 20))) equal segments across T. Each segment's pace = content words whose midpoint falls in it ÷ segment length × 60. The fastest segment is highlighted; the reading is a template such as "Your pace stayed close to 130 wpm, with one faster section near the middle."

### 6.7 Hesitations (acoustic safety net)

Catches drawn-out sounds the transcript missed:

1. Take the VAD speech regions.
2. Remove every token's time span, widened by 0.08 s on each side.
3. Keep leftover intervals of 0.3 to 3.0 s whose frames are mostly voiced (pYIN voiced probability above 0.5 on average) and that don't touch a filler token.

Each one is a possible hesitation, shown as "Possible hesitations: 3" labelled **Estimated**. They are not added to the filler total, but count at half weight in the fluency subscore.

### 6.8 Pitch and loudness

- **Pitch:** `librosa.pyin(y, fmin=65, fmax=600, sr=16000, frame_length=1024, hop_length=320)`, computed only inside speech regions to save time. Use frames with voiced probability above 0.5, then drop frames more than one octave from the median (pitch-tracking jumps). Fewer than 50 such frames (1 s) leaves pitch, and vocal variety, not measured.
  - **Why 600 Hz (speech-v1.2):** with 400 Hz, a higher voice's rises were cut off. A real talk with a median of 272 Hz lost 10.8% of its voiced frames (all on smooth contours, entered by glides, so real rises, not octave errors), and its range read 7.1 instead of 9.4 semitones. On synthetic voices with a known contour, a 350 Hz voice read 4.0 instead of 4.9 semitones, with 19% gross errors. 600 Hz tracks voices from 90 to 350 Hz to within 10 cents median and costs no measurable time. The hesitation check (6.7) keeps 65 to 400 Hz.
  - **Synthetic voices:** some text-to-speech voices (e.g. Windows' Microsoft David) give pYIN voiced probabilities far below real speech (median 0.02 on frames pYIN calls voiced), so their vocal variety reads not measured. A synthetic 90 Hz voice keeps 46% of its frames, so low pitch alone isn't the cause. Use a real recording, or a voice such as Microsoft Zira, for end-to-end checks.
  - **Pitch variation (Hz):** standard deviation of the remaining f0 values; shown on the report (FR9.4).
  - **Pitch range (semitones):** 12 × log2(p90 ÷ p10); used for scoring, so deep and high voices are judged equally.
- **Loudness:** RMS in 50 ms frames over speech frames, in dB; averaged per second of speech.
  - **Loudness variation (dB):** p90 − p10 of the per-second values.
- **Windows for observations:** rolling 45 s windows of pitch range, and 20 s windows of loudness relative to the talk's median.

### 6.9 Pace consistency (replaces rhythm in FR9.4)

How evenly the pace holds across the talk, from the pace-chart segments that contain at least 10 content words (nearly silent segments are skipped):

```latex
CV = \frac{\operatorname{std}(\text{segment wpm})}{\operatorname{mean}(\text{segment wpm})} \qquad \text{pace consistency} = \operatorname{round}\left(100 \times \operatorname{clamp}\left(1 - \frac{CV}{0.5},\ 0,\ 1\right)\right)\%
```

A perfectly even pace gives 100%; a CV of 0.12 gives 76%; a CV of 0.5 or more gives 0%. Shown as "Pace consistency 76%", labelled Measured, with the hint "How evenly your pace held across the talk". Some variation is natural, so scoring gives full marks from 80% up. Fewer than 3 usable segments: shown as "Not enough speech to measure".

### 6.10 Scoring

`ramp(x, a, b)` rises linearly from 0 at a to 1 at b (falling when a > b), clamped to 0..1. All numbers below live in `scoring/speech_v2_1.yaml` (version `speech-v2.1`), and each result stores the version it was scored with, so older reports keep their earlier scores.

| Subscore | Formula | Weight |
| --- | --- | --- |
| Pace | 0.75 × band + 0.25 × consistency. Band = 100 between 120 and 160 wpm, falling linearly to 0 at 90 and at 200 wpm. Consistency = 100 × ramp(pace consistency %, 50, 80) | 30% |
| Fluency | e = definite fillers/min + 0.5 × (contextual fillers + repeats + false starts + hesitations)/min. Fluency = 100 × ramp(e, 12, 0.5): full marks at 0.5 or fewer per minute, 0 at 12 or more | 35% |
| Pausing | 100 − 50 × ramp(long mid-sentence pauses/min, 0.3, 1.5) − 40 × (1 − ramp(boundary pauses/min, 1, 4)) − 20 if continuity > 95%; clamped to 0..100 | 15% |
| Vocal variety | 80 × ramp(pitch range in semitones, 3, 8) + 20 × ramp(loudness variation in dB, 5, 12) | 20% |

Speech score = round(0.30 × pace + 0.35 × fluency + 0.15 × pausing + 0.20 × vocal variety). With low confidence, the score is still shown, with a note that audio quality may have affected it. The thresholds started as reasoned values; speech-v2 adjusted them on the team's study clips, speech-v2.1 calibrated the scale on the same talks, and the hand-labelled accuracy study (10.2) may adjust them again as a new version.

**speech-v1.1 changes from speech-v1:** boundary pauses and openers use punctuation sentences (6.4, 6.6); the fluency ramp is 6 → 0.5 events a minute (was 8 → 1); "Slow down in faster sections" joins the recommendations, and a talk with a severity 2+ observation always gets at least one recommendation (6.12); observation quotes read You said “…” (6.11).

**speech-v1.2 changes from speech-v1.1:** pitch is tracked up to 600 Hz instead of 400 (6.8). No scoring number changed; vocal variety rises only for voices that go above 400 Hz.

**speech-v2 changes from speech-v1.2** (13 December 2026, from the team's 10 study clips scored before hand labelling; see `accuracy-study-preliminary.md`): fluency reaches 0 at 12 events a minute instead of 6, because 6 is about an ordinary conversational rate (roughly 6 disfluencies per 100 words) and it put 4 of the 10 talks at 0, so the score no longer told them apart; full pace marks from 110 wpm instead of 120; "Pick up the pace" below 110 wpm instead of 120 (it told talks at 118 and 119 wpm to speed up); "Prepare your transitions" from 0.6 long mid-sentence pauses a minute instead of 0.3 (it fired on 6 of the 10, including one with a pausing score of 95). The weights are unchanged. Reports scored earlier keep their speech-v1.2 (or older) scores.

**speech-v2.1 changes from speech-v2** (13 December 2026, score calibration; report section 4.10): average talks scored 80 to 90, because most subscores started at or near 100. Full marks are now harder to reach in each subscore, instead of a curve on the final score, so the subscores, summary and strengths stay consistent with the score: pace band 120–160 wpm (was 110–160), 0 at 90 and 200 (was 80 and 210); consistency 50 → 80% (was 40 → 70%); fluency full at 0.5 events a minute (was 1), 0 at 12 as before; pausing takes up to 40 off below 4 boundary pauses a minute (was 30 below 2), so it reaches 100 only with pauses where sentences end; vocal variety pitch 3 → 8 semitones (was 2 → 6) and loudness 5 → 12 dB (was 4 → 10). Targets on the 12 talks: median 60–70, best 85 or more, Kendall tau-b against speech-v2's ranking 0.9 or more. Result: median 72, best 92, tau-b 0.954. The weights and every recommendation trigger are unchanged; "Vary your voice" still fires below a vocal variety of 60, which now means a narrower pitch range than before. Reports scored earlier keep their speech-v2 (or older) scores. Reproduce with `python -m analysis.dev.calibration` and `python -m analysis.dev.calibration_grid`.

### 6.11 Observations

Each observation is `{t, t_end, type, severity 1 to 3, positive, text, metric}`. Texts are templates filled from the data. Words quoted from the talk are introduced with “You said”, so they read as the speaker's words rather than ours.

| Type | Rule | Example text | Severity |
| --- | --- | --- | --- |
| strong\_pause (positive) | Boundary pause (6.6) of 1.2 to 3.0 s | Strong pause before you said “Our second priority is…” (the next sentence's first words) | 1 |
| hesitation\_pause | Mid-sentence pause over 2.0 s | 2.6-second pause in the middle of a sentence | 2 |
| fast\_section | Segment pace above max(170, average × 1.2) | Pace rose to about 172 wpm during this part | 2 |
| slow\_section | Segment pace below min(100, average × 0.8) | Pace dropped to about 92 wpm here | 1 |
| filler\_cluster | 3 or more fillers in any 30 s window (severity 3 at 5 or more) | 4 filler words in 30 seconds. You said “um” ×3, “like” | 2 or 3 |
| repeated\_opener | The same opener on 3 or more sentences in a row (6.4: punctuation sentences) | You said “So” to start three sentences in a row | 2 |
| monotone\_stretch | A 45 s window with pitch range under 2 semitones | Your voice stayed flat for about 45 seconds | 2 |
| repetition | 2 or more repeats or false starts within 15 s | Several restarts here. You said “we we”, “th-” | 1 |
| quiet\_section | A 20 s window 10 dB or more below the talk's median loudness | Your voice got much quieter here | 1 |

**Choosing which to show:** merge overlapping observations of the same type; rank by severity, then size of the effect; keep at least one positive observation if any exist; take the top 8; sort by time.

### 6.12 Summary and recommendations

**Summary (FR9.1):** two sentences from templates, chosen from the subscores furthest from their ideal. Example: "Your pace was mostly steady at 132 wpm, with one faster section near the middle. Filler words were rare, and your voice had good variety."

**Recommendations (FR9.8):** each candidate is tied to a finding and to a Module 2 focus area.

| Trigger | Title | Focus area |
| --- | --- | --- |
| Average pace above 160 | Slow your pace | steady\_pace |
| Average pace below 110 | Pick up the pace | steady\_pace |
| Pace consistency below 60% | Keep an even pace | steady\_pace |
| Last segment is the fastest | Slow your close | steady\_pace |
| A pace-chart segment (10+ words) above max(170, average × 1.2), as fast\_section | Slow down in faster sections | steady\_pace |
| Fluency below 70 | Replace filler words | filler\_words |
| repeated\_opener observed | Vary how you start sentences | filler\_words |
| Boundary pauses below 1 a minute | Pause after key ideas | pausing |
| Long mid-sentence pauses: 0.6 or more a minute | Prepare your transitions | pausing |
| Vocal variety below 60 | Vary your voice | vocal\_variety |

Rank candidates by (100 − the subscore they belong to) × that subscore's weight, keep one per focus area (the first in the table's order wins within an area), and take the top 3. **Never none while a problem shows:** if no trigger fired but an observation of severity 2 or more exists, take one recommendation from the top such observation (by severity, then size of effect): fast\_section → Slow down in faster sections, filler\_cluster → Replace filler words, repeated\_opener → Vary how you start sentences, hesitation\_pause → Prepare your transitions, monotone\_stretch → Vary your voice. The report says "No changes to suggest" only when there is no such observation. Each has a short text (at most 15 words) used when concise cues is on, and a longer one (at most 35 words) otherwise. Each also lists 2 exercises from the catalogue for that focus area at the user's level, with a link to the Exercises page.

**Strengths:** the two best subscores (70 or above) each get a one-line strength, saved in the result for Module 9's Overview tab.

### 6.13 Speech result contract (for Module 8)

Saved in `analysis_results.result`. Module 8 reads `status`, `score`, `subscores` and `quality.confidence`; the report reads everything.

```json
{
  "schema": "speech-result-1",
  "scoring_version": "speech-v2.1",
  "status": "ok",
  "unavailable_reason": null,
  "duration_s": 494.2,
  "speaking_span_s": 486.9,
  "quality": {"confidence": "high", "warnings": [], "speech_ratio": 0.81, "snr_db": 21.4, "loudness_dbfs": -23.8, "clipping_ratio": 0.0},
  "metrics": {
    "avg_wpm": {"value": 132, "unit": "wpm", "label": "measured"},
    "pace_consistency": {"value": 76, "unit": "%", "label": "measured"},
    "fillers_total": {"value": 7, "definite": 5, "contextual": 2, "per_min": 0.86, "label": "measured"},
    "longest_pause": {"value": 2.4, "unit": "s", "label": "measured"},
    "pitch_variation": {"value": 31.5, "unit": "Hz", "label": "measured"},
    "pitch_range": {"value": 5.2, "unit": "semitones", "label": "measured"},
    "loudness_variation": {"value": 7.9, "unit": "dB", "label": "measured"},
    "hesitations": {"value": 3, "label": "estimated"}
  },
  "fillers_by_word": {"um": 3, "uh": 2, "like": 2},
  "pace_segments": [{"s": 0.0, "e": 40.6, "wpm": 126}],
  "subscores": {"pace": 92, "fluency": 88, "pausing": 74, "vocal_variety": 83},
  "score": 86,
  "summary": "...",
  "strengths": ["..."],
  "observations": [{"t": 48.0, "t_end": 49.4, "type": "strong_pause", "severity": 1, "positive": true, "text": "..."}],
  "recommendations": [{"title": "Pause after key ideas", "text": "...", "area": "pausing", "exercises": ["the-power-pause", "pause-for-emphasis"]}]
}
```

When `status` is `unavailable`, only `schema`, `status`, `unavailable_reason` and `quality` are filled, and `score` is null.

### 6.14 Retention

An hourly backend task (also run at start-up) finds sessions whose `retention_expires_at` has passed and whose `media_status` isn't deleted, deletes both R2 objects, and sets `media_status = deleted`. As a backup, an R2 lifecycle rule deletes any object older than 15 days. The transcript, results and report are kept.

Built in Phase 9 as `app/services/retention.py`: batches of 50; an object R2 fails to delete leaves the row unmarked, so the next pass retries it; `RETENTION_ENABLED` (default on) turns the task off on a machine. Checked live on 9 December 2026: both objects deleted, `media_status = deleted`, the result kept, playback 410 `recording_deleted`, and a second pass found nothing.

## 7. Runners: local GPU and Modal

The same `analysis/` package runs in two places, chosen by `ANALYSIS_RUNNER`. Both claim a run, write progress and results to Supabase themselves, and call `finish_session_if_complete`, so the rest of the app can't tell them apart.

|  | `local` (fallback) | `modal` (default: development and deployed) |
| --- | --- | --- |
| Where | `python -m app.worker` on the laptop, NVIDIA RTX A1000 6 GB | Modal function `analyze_session`, T4 GPU, free plan ($5 a month credit, no card) |
| How a run starts | The worker polls `claim_next_run('local', ['speech'])` every 2 s | `audio-complete` calls `analyze_session.spawn(run_id)`; the function claims that run with `claim_run(p_id, 'modal')` (add to 4.6) |
| Model loading | Loaded once at start-up and kept on the GPU | Weights baked into the image at build time; container stays warm for 60 s after a job, then stops |
| Parallel runs | One at a time (6 GB GPU) | One per container, at most 2 containers |
| Limit | None | `MODAL_MONTHLY_RUN_LIMIT` (6.1) |

### 7.1 Local worker

Used when the month's Modal credit runs out, or to work offline. Setting it up is optional until then. Built as `app/worker.py` (`python -m app.worker`, `--check` to test the setup only). It uses the same `analysis.runner.process` as Modal, with CrisperWhisper's `transformers` backend by default. If the database can't be reached, it retries every 10 s and logs that once.

- **Install:** PyTorch's CUDA build (not the default CPU build); check `torch.cuda.is_available()` at start-up and refuse to start with a clear message if it's False (unless `ANALYSIS_DEVICE=cpu` is set on purpose).
- **Run:** fp16 on the GPU. A heartbeat thread updates `heartbeat_at` every 15 s. Ctrl+C finishes the current step, puts the run back in the queue and exits.
- **Logs:** step timings go into `metrics_ms`, so GPU time per minute of audio can be measured for the Modal cap.

### 7.2 Modal app

`modal_app/analysis.py`:

- **Image:** Debian slim, Python 3.12, PyTorch with CUDA, CrisperWhisper, librosa, Silero VAD, soundfile, boto3 and supabase-py, plus the model weights downloaded during the image build, so a cold start doesn't download them.
- **Function:** `@app.function(gpu="T4", timeout=900, scaledown_window=60, max_containers=2, secrets=[...])`.
- **Secrets** (stored in Modal, never in the repo): Supabase URL and service role key, R2 endpoint and keys.
- **Deploy:** `modal deploy modal_app/analysis.py`. The backend needs `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET` to spawn jobs.

### 7.3 Watchdog

A backend task runs every minute:

- **Lost dispatch:** a Modal run still queued after 2 minutes is spawned again.
- **Stale heartbeat:** a running run with no heartbeat for 2 minutes is re-queued if it has attempts left, else failed (with `finish_session_if_complete`).
- **Timeout:** a run started more than 15 minutes ago is failed with `timeout`.

Each run stores the environment that dispatched it (`analysis_module_runs.environment`: the backend's `MODAL_ENVIRONMENT`, or `local`), set when the backend queues or retries it (migration `20261216000000`). A watchdog only re-sends, re-queues or fails runs of its own environment, so a laptop on Modal `dev` and the deployed app on `main` share one database safely, and `claim_next_run('local', …)` only takes runs queued for the local worker. Built as `app/services/analysis_watchdog.py`, started with the backend (`WATCHDOG_ENABLED`, on by default; set it to false to turn the watchdog off on a machine); the rules live in `watchdog_runs` and `redispatch_queued_runs` (4.6). A re-queued run is spawned again at once with the Modal runner; with the local runner nothing is spawned, because the worker polls. A failing pass is logged once until one succeeds.

### 7.4 Getting ready to deploy

Built now, so deployment later is configuration only:

- Dockerfiles for the backend API (including LibreOffice and its Module 2 needs) and for the analysis pipeline.
- Every setting from environment variables; no laptop paths; temporary files in the system temp folder.
- `GET /api/health` reports database, R2, runner type and (for local) GPU status. Built: `database` and `storage` are `{ok, ms}` (a 3-second probe each, the answer cached for 30 seconds so the public endpoint can't load either service), `analysis` is `{runner, environment}` for Modal or `{runner, gpu: {available, name, reason}}` for local, and `status` is `degraded` when the database or R2 doesn't answer (still 200). No keys, URLs or error text. `HEALTH_PROBES_ENABLED` turns the probes off.
- Built: `backend/Dockerfile` (the API: Python 3.12 slim, LibreOffice Impress and fonts, `app/` only, a non-root user, a health check on `/api/health`) and `analysis/Dockerfile` (the pipeline; Modal builds it). Each has its own ignore file, so neither build ever receives `.env`, recordings or saved transcripts.

The deployed setup, done before the final evaluation: backend on an Oracle Cloud Always Free VM (4 ARM cores, 24 GB), frontend on Cloudflare Pages, plus Supabase, R2 and Modal as above. The ARM VM runs the API and the scheduled tasks; it never runs the models.

### 7.5 Developing on Modal

The backend and frontend run on the laptop as usual; only analysis jobs run on Modal. The Modal function reaches Supabase and R2 over the internet, exactly as it will when deployed.

- **Two Modal environments:** `dev` for development and `main` for the deployed app, with separate secrets, so test runs never mix with real ones. The backend picks one with `MODAL_ENVIRONMENT`.
- **Fast iteration:** `modal serve modal_app/analysis.py` reloads code changes automatically while you work. `modal run modal_app/analysis.py::analyze_file --path samples/talk1.wav` runs the pipeline on one local file and prints the result, without the database.
- **Transcribe once, reuse many times:** `analyze_file --save-transcript` writes the transcript to `analysis/dev/transcripts/<name>.json`. `python -m analysis.dev.replay <name>` then runs every step after transcription (fillers, pace, pauses, pitch, scoring, observations, recommendations) on the laptop's CPU in seconds, using the saved transcript and the WAV file. Use this for almost all work on sections 6.5 to 6.12; it costs no credit.
- **Credit budget:** `MODAL_MONTHLY_RUN_LIMIT = 120` in `dev`; use clips just over the 2-minute minimum for routine checks and full 10-minute talks only for the benchmark and the accuracy study. Every run's GPU seconds are logged in `metrics_ms`, so actual spend can be checked against the $5 monthly credit.
- **When the credit runs out:** set `ANALYSIS_RUNNER=local` and continue on the RTX A1000 (7.1), or use replay mode.

## 8. Frontend

Same structure and styling as Modules 1 and 2: the Module 2 sidebar and top bar, `global.css`, lucide icons, and the 44 px target and accessibility rules.

### 8.1 Routes

| Path | Page | Reached from |
| --- | --- | --- |
| `/upload` | UploadPage (M7) | Sidebar "Upload video"; Dashboard |
| `/reports/:sessionId` | ReportPage, Speech & Voice tab (M9) | Notification, Dashboard "Open report", Active analysis |
| `/reports/:sessionId?tab=speech` | Same, a tab chosen by URL so reloads keep it | Tab clicks |

The Reports list page (history, comparison) belongs to Module 10; until then "Reports" in the sidebar opens the newest report.

### 8.2 Upload page (M7)

- **Layout:** one centred column, as in the Module 2 import page: drop area, then the chosen file (thumbnail, name, length, size), title, reference script, consent, and the Upload & analyze button at the bottom right.
- **Processing in a Web Worker:** the Mediabunny conversion runs in a worker so the page stays responsive; the page shows one progress bar with the stage name ("Preparing audio", "Compressing video 42%", "Uploading audio", "Uploading video 63%").
- **After the audio upload:** a message says analysis has started and the user can open the Dashboard; a warning appears if they try to close the tab before the video finishes.
- **Hook:** `useRecordingUpload()` holds the state machine: idle, checking, preparing, uploading\_audio, uploading\_video, done, error, cancelled.

### 8.3 Report page and Speech & Voice tab (M9)

- **Header (FR8.1, FR8.2):** title with a session switcher, "Uploaded recording · date · duration", the speech score marked "Speech only" until Module 8, and a status pill.
- **Tabs (FR8.4):** all five shown; Body Language, Facial Engagement and Content & Script say "Coming with Module 5", 6 or 7; Overview shows the speech summary until Module 9.
- **Speech & Voice tab**, following M9:
  - Analysis summary: score ring and summary sentences.
  - Key metrics: Average pace, Filler words (with the certain/likely split), Longest pause, Pitch variation, **Pace consistency** (in place of Rhythm), each with a Measured or Estimated chip. Possible hesitations show as a small line under Filler words.
  - Timestamped observations: time, text and a play control.
  - Pace throughout your talk: bar chart of the segments with the fastest highlighted, the reading under it, and a hidden table for screen readers.
  - Coaching recommendations: numbered, each with links to its exercises.
- **Playback:** a video panel opens on the first play click and seeks to the observation's time (starting 2 seconds early for context). The viewing link comes from `GET /recordings/{id}/playback` and is fetched again shortly before it expires. After retention, play controls are disabled with the reason.
- **Other states:** processing (progress bar with the current step, live through Realtime), quality warning banner, speech unavailable (reason and Retry while the audio is stored), failed.

### 8.4 Components and helpers

| Name | Purpose |
| --- | --- |
| `UploadDropzone`, `RecordingFileCard`, `ReferenceScriptSelect`, `ConsentField`, `StageProgress` | Upload page |
| `lib/media/prepareRecording.js` (worker) | Mediabunny read, WAV extraction, 720p conversion, with progress messages |
| `lib/media/uploadPut.js` | PUT with progress, one retry, abort for Cancel |
| `ReportHeader`, `ReportTabs`, `ScoreRing`, `MetricCard`, `EvidenceChip` | Report shell |
| `ObservationList`, `PaceChart`, `RecommendationList`, `QualityBanner`, `RecordingPlayer` | Speech & Voice tab |
| `useSessionProgress(id)`, `useSpeechResult(id)`, `usePlaybackUrl(id)` | Realtime progress, the result row, and the signed viewing link |

The dashboard's Active analysis card and Recent sessions table already read `sessions`; they only need the new statuses and the `/reports/:id` link.

## 9. Security and privacy

Recordings of people's faces and voices are the most sensitive data in IntelliSpeak, so access is narrow and short-lived.

| Risk | Control |
| --- | --- |
| Someone else watching a recording | R2 bucket is private. Viewing links are presigned per object, valid for 1 hour, and issued only after checking the session belongs to the caller (SEC-2, FR7.4) |
| Uploading somewhere else or something else | Upload links are valid for 15 minutes, locked to one key under `{user_id}/{session_id}/` and one content type. Every object is checked by `HEAD` (and, for audio, its WAV header) and deleted if wrong (5.2) |
| Leaked storage keys | R2 keys exist only in the backend `.env` and Modal secrets; the browser only ever gets presigned links. The R2 token is scoped to the one bucket |
| Recordings kept too long | 14-day retention task plus an R2 lifecycle rule as backup; immediate deletion when a session is deleted (FR15.11) |
| No consent | No upload links without `recording_consent = true`; the consent text and time are stored on the session |
| Data sent to third parties | Audio goes to Modal (deployed runner) only for processing; nothing is sent to Gemini or any other AI service in this module. The privacy notice says so |
| Reading other users' results | RLS on `transcripts`, `analysis_results` and `analysis_module_runs` (select own); writes only by the service role |
| Pipeline writes as service role | The pipeline only writes rows for the run it claimed, and checks the run's `user_id` matches the session before writing |
| Free credit drained | Monthly Modal cap, at most 2 containers, 60-second scale-down; upload limits stop very long files |
| Malformed media crashing the browser | Mediabunny runs in a Web Worker; any error ends that upload with a message, without affecting the page |
| Logs | Ids, durations, sizes and error codes only; never transcript text or presigned URLs |

R2 bucket CORS allows `PUT` and `GET` only from the app's own origins (localhost in development, the deployed domain later), with `Content-Type` as the only allowed request header.

## 10. Testing, accuracy study and build order

Automated tests never load CrisperWhisper; they use hand-made word timelines and generated audio, so they run in seconds. Real-model checks are separate scripts.

### 10.1 Automated tests

| Area | What's checked |
| --- | --- |
| Filler rules | Each group in 6.5 with positive and negative examples (“I would like to” is not a filler; “it was, like, huge” is); Urdu fillers; certain/likely split |
| Repeats and false starts | Single and phrase repeats, allowed doubles, cutoffs |
| Pauses and pace | Hand-built timelines with known gaps: pause counts, long pauses, longest pause, boundary vs mid-sentence, average pace, articulation rate, continuity |
| Pace chart and consistency | Segment count for short and long talks; even vs uneven pace; too few usable segments |
| Hesitations | Generated voiced tones in gaps between words are found; silence and filler-covered tones are not |
| Pitch and loudness | Generated tones with known pitch movement (for example 120 to 180 Hz) give the expected Hz and semitone values within 5%; known loudness steps |
| Quality gate | Silence, very quiet, clipped and noisy generated files produce the right errors and warnings |
| Scoring | `ramp`; each subscore at boundary values; the weighted total; version stored |
| Observations and recommendations | Each rule fires on a crafted case and not otherwise; selection keeps at most 8 and one positive; one recommendation per focus area; concise vs long text |
| Job system | Claiming with two workers at once gives each run to one; heartbeat expiry re-queues; second failure marks failed; `finish_session_if_complete` is idempotent and sets complete, partial or failed correctly |
| API | Consent, length and cap checks; presigned links; `HEAD` checks reject wrong size or type and delete the object; WAV header check; playback 410 after retention; another user gets 404 |
| Browser | `prepareRecording` on short sample files (MP4, MOV, WebM): WAV header and duration, 720p output, fallback path; upload state machine including Cancel |
| End to end (mocked) | Upload page to report with a fake runner that returns a fixed result: progress updates, every report section, playback seek |

### 10.2 Accuracy study (for the evaluation chapter)

1. Team members record 10 talks of 2 to 3 minutes each: different speakers, some with deliberate fillers, some in a noisy room.
2. A person marks every filler, repeat and pause over 0.5 s by hand (Audacity labels are enough), and counts the words.
3. Run plain Whisper and CrisperWhisper on all 10.
4. Report:
   - Filler precision and recall for both models. This shows the improvement the SRS reference \[8\] points to.
   - Pace error against the hand count (target within 5%).
   - Longest-pause error (target within 0.2 s).
5. Adjust the scoring thresholds if needed and publish them as `speech-v2`.

Tooling (Phase 9, ready, not yet run): the team guide [accuracy-study.md](accuracy-study.md) (recording mix, Audacity labels `F:`, `R:`, `P`, `START`, `END`, the reference text with `{fillers}`, the manifest), `backend/analysis/dev/study.py` (`check` and `compare`) and `backend/modal_app/study_app.py` (both models on a T4, a separate app that is never deployed). Plain Whisper is `large-v3-turbo` through faster-whisper, the same size as the CrisperWhisper turbo the app uses. Both transcripts go through the app's own filler, repeat and pause rules, so the difference between the columns is the transcription alone.

### 10.3 Model benchmark (first task)

On Modal's T4 (the GPU used in development and production), with one 2-minute and one 10-minute recording, run CrisperWhisper `medium`, `turbo` and `large`. Record processing time, GPU seconds, peak GPU memory and fillers found. Choose the most accurate model that processes a 10-minute talk in under 3 minutes. The GPU seconds per run set `MODAL_MONTHLY_RUN_LIMIT` for production. Repeat the chosen model once on the laptop's RTX A1000 to confirm the local fallback works within 6 GB.

### 10.4 Build order

1. **Benchmark and foundations:** model benchmark (10.3); migration; R2 bucket, CORS and lifecycle rule; `analysis/` package skeleton; job functions; the Modal app with dev and main environments and replay mode (7.5); Dockerfile for the pipeline. The local worker can follow later.
2. **Upload path:** `POST /recordings`, presigned links, upload checks, `audio-complete` and `video-complete`; the Upload page with browser preparation and progress.
3. **Transcription:** audio loading, quality gate, CrisperWhisper, transcript storage, progress.
4. **Speech metrics:** fillers, repeats, pauses, pace, pace chart, pace consistency, hesitations.
5. **Voice:** pitch and loudness.
6. **Scoring and feedback:** subscores, score, observations, summary, recommendations, result contract.
7. **Report:** report shell, Speech & Voice tab, playback, all states; Dashboard links.
8. **Deploy readiness:** watchdog, monthly cap, health check, backend Dockerfile, local fallback worker; one full run through the main Modal environment.
9. **Hardening:** retention task, accuracy study (10.2), threshold tuning, layout checks at 1920, 1366, 820 and 390 px and 200% zoom, mocked and live end-to-end runs, Module 4 report.

### 10.5 Definition of done

- Every FR in section 2 passes its acceptance check, except FR8.3 (moved to Module 9).
- All automated tests pass and the production build succeeds.
- One real recording has gone through both the local runner and Modal, with matching results.
- The accuracy study table is in the Module 4 report.
- Migrations applied with the CLI, so the migration history stays correct.

## 11. Risks, limitations and SRS deviations

The main risks are model speed and the small Modal free credit; both are measured in the first phase, before the rest is built on them.

### 11.1 Risks

| Risk | Effect | Mitigation |
| --- | --- | --- |
| CrisperWhisper too slow on the T4, or too large for the laptop fallback | Long waits in development | Benchmark first (10.3); `medium` or `turbo` fallback; `CRISPER_MODEL` setting |
| CrisperWhisper misses fillers for some accents | Undercounted fillers | Acoustic hesitation net (6.7); accuracy study with your own speakers; Urdu filler list |
| Contextual filler rules misfire | “Like” or “so” miscounted | Shown separately as “likely” and labelled Estimated; weighted half in scoring; rules tested on real examples |
| $5 Modal credit runs out | Analyses pause until next month | Monthly cap with a clear message; replay mode for most development (7.5); local runner always available; add a card ($30 a month) for the evaluation period if needed |
| Browser can't compress (older Safari or Firefox) | Upload refused for large files | Fallback for originals up to 100 MB; message to use Chrome or Edge |
| Weak phones are slow to compress | Long “Preparing” step | Progress bar; audio is ready and uploaded first, so analysis starts early |
| Video upload interrupted after the audio arrived | Speech report without playback | Report works from audio; playback falls back to the audio file |
| CrisperWhisper licence | Standard models are for non-commercial research use | Fine for the FYP; commercial use would need a licence from its authors |

### 11.2 Known limitations

- English only, as the SRS states (LI-5, OE-6); Urdu fillers are counted, but Urdu speech is not transcribed reliably.
- Fillers like “like” and “so” are judged by rules, not meaning, so some are estimates.
- Pitch and loudness depend on the microphone and room; quality warnings flag poor audio but can't fix it.
- The overall score shows only the speech score until Module 8.
- Download Report (FR8.3) waits for Module 9.
- Live practice (Module 3) is not built; its live coach will reuse this module's pace, filler and pause functions.

### 11.3 Deviations from the SRS

| SRS item | Deviation | Reason |
| --- | --- | --- |
| FR9.4 “speaking rhythm in BPM” | Replaced by pace consistency (%) | Speech has no musical beat, so a BPM figure would mean little to users; consistency is measurable and actionable. Agreed with the project owner |
| SI-5.1 “OpenAI Whisper” | CrisperWhisper, a fine-tuned Whisper | Standard Whisper drops many filler words, which the SRS's own reference \[8\] reports; filler detection is central to the product |
| FR7.1 and FR7.2 “up to 100 MB” | Larger originals accepted when the browser can compress them to under 110 MB; length limits of 2 to 10 minutes added | Phone videos are often several hundred MB; compression keeps uploads small and storage free |
| FR15.1 “up to 500 MB” | Same as above | FR7.1 and FR15.1 disagree; the stricter size after compression is used |
| FR8.3 Download Report | Moved to Module 9 | The downloadable report needs all categories |
| Module 10 FE-1 and FE-2 (upload) | Built here, speech only | Module 4 needs an input while Module 3 is skipped |

## 12. Mockups

The SRS mockups M7 and M9 are the design reference. Build them in the current IntelliSpeak style (the Module 2 sidebar, top bar and spacing), with the changes listed under each.

### M7 Upload Recording

![SRS mockup M7: Upload Recording](mockups/srs-m7-upload-recording.png)

Changes from the SRS mockup:

- Sidebar and top bar as in Module 2 ("Upload video" item, breadcrumb only on inner pages).
- Drop area text: "MP4, MOV or WebM · 2 to 10 minutes".
- After choosing a file: a file card (thumbnail, name, length, size), a **Title** field, the reference script dropdown, and a **consent tick** under the privacy notice: "Only you can see this recording. It's deleted after 14 days; your scores and report are kept."
- While processing: one progress bar with the stage name, replacing the buttons; Cancel stays available.

### M9 Analysis & Feedback, Speech & Voice tab

![SRS mockup M9: Speech and Voice tab](mockups/srs-m9-speech-voice.png)

Changes from the SRS mockup:

- Header shows the speech score labelled "Speech only" until Module 8; the Speech & Voice tab opens by default for now.
- The **Rhythm 60 BPM** card becomes **Pace consistency 76%** (“How evenly your pace held”).
- Filler words card shows the split: “7 total · 5 certain, 2 likely”, with “Possible hesitations: 3 (Estimated)” under it.
- Each recommendation gets a “Practise: 2 exercises” link to the Exercises page.
- A quality banner appears above the summary when audio warnings exist.
