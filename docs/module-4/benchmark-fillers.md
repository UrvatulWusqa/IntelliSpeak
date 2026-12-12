# Module 4 model benchmark (spec 10.3)

Run on 2026-12-07 in the Modal `dev` environment on one Tesla T4 per model (CrisperWhisper 2.1.0, CTranslate2 backend, float16). Wall time for the whole benchmark, models in parallel: 37.6 s. Numbers only: the transcripts stay on the laptop (git-ignored) for replay.

## Per model (one fresh container each)

| Model | Container start to call (s) | Model load (s) | Function time, all clips (s) | Busy GPU seconds (load + all clips) | Peak GPU memory (MiB) | Above baseline (MiB) |
| --- | --- | --- | --- | --- | --- | --- |
| medium | 0.830 | 7.7 | 10.9 | 10.9 | 2633 | 2196 |
| turbo | 0.940 | 7.8 | 10.1 | 10.0 | 2953 | 2516 |
| large | 1.1 | 8.8 | 19.2 | 19.1 | 4585 | 4148 |

## Per clip

| Model | Clip | Audio (s) | Transcribe (s) | Real-time factor | Projected for 10 min (s) | GPU s per cold run (load + transcribe + 60 s idle) | Words | Fillers | Filler words | Cut-offs | Events | Word agreement with large |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| medium | fillers | 103.5 | 3.2 | 0.031 | 18.5 | 70.9 | 217 | 6 | uh 3, um 3 | 2 | 0 | 0.984 |
| turbo | fillers | 103.5 | 2.2 | 0.021 | 12.7 | 70.0 | 215 | 7 | um 4, uh 3 | 2 | 0 | 0.993 |
| large | fillers | 103.5 | 10.3 | 0.100 | 59.9 | 79.1 | 214 | 6 | uh 3, um 3 | 2 | 0 | 1.0 |

Notes:

- Real-time factor = transcription time / audio length; the 10-minute projection assumes it stays linear.
- GPU seconds per cold run add the 60 s `scaledown_window` a container stays up after a job; at about $0.59 per T4 hour this sets `MODAL_MONTHLY_RUN_LIMIT`.
- Fillers found are only a rough stand-in for accuracy. Word agreement compares content words with `large` (1.0 = identical); the accuracy study (10.2) measures real accuracy against hand transcripts.
- Peak memory is the whole device as NVML reports it, which includes the CUDA context.
## Fillers against the speaker's list

The clip was recorded from a script with 22 fillers, 3 repeated phrases and 1 restart, listed by hand.
Compared with `python -m analysis.dev.filler_check samples/fillers.txt fillers.medium fillers.turbo fillers.large`.
Cells are found / missed / extra.

| Filler | Listed | medium | turbo | large |
| --- | --- | --- | --- | --- |
| um | 4 | 3 / 1 / 0 | **4 / 0 / 0** | 3 / 1 / 0 |
| uh | 3 | 3 / 0 / 0 | 3 / 0 / 0 | 3 / 0 / 0 |
| so | 3 | 3 / 0 / 0 | 3 / 0 / 0 | 3 / 0 / 0 |
| basically | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 2 / 0 / 0 |
| like | 3 | 3 / 0 / 1 | 3 / 0 / 1 | 3 / 0 / 1 |
| actually | 2 | 2 / 0 / 0 | 2 / 0 / 0 | 2 / 0 / 0 |
| you know | 1 | 1 / 0 / 1 | 1 / 0 / 1 | 1 / 0 / 1 |
| I mean, well, kind of, sort of | 1 each | all found | all found | all found |
| **Total** | **22** | **21 / 1 / 2** | **22 / 0 / 2** | **21 / 1 / 2** |

- **um / uh** (marked as fillers by the model itself): turbo got all 7. medium and large both missed the "um" that opens the clip at 0.0 s.
- **Contextual fillers** (so, like, you know...) are counted every time the words appear, because section 6.5 decides later whether each use is a filler. The extra "like" is an ordinary use ("sort of like having"), and the extra "you know" was transcribed identically by all three models, so it was probably said but not listed. Neither is a model error.
- **Repeats:** all three models kept all three repeated phrases verbatim.
- **Restart:** all three transcribed it, with "let me say that" spoken twice before "again", so the exact listed wording doesn't match, but nothing was lost.
- **Cut-offs:** each model marked 2 false starts, but not the same ones: medium at 28 s and 35 s, turbo and large at 23 s and 95 s. The list doesn't cover cut-offs, so this can't be scored here.
- **Coverage:** CrisperWhisper's loop guard fired once; every transcript still covers the whole clip (largest gap 1.8 s).

## Modal cost (from `modal billing report`)

| Run | T4 | CPU + memory + egress | Total |
| --- | --- | --- | --- |
| This filler benchmark (3 models, 1 clip) | $0.0107 | $0.0007 | **$0.0114** |
| First benchmark (3 models, 2 clips) | $0.0186 | $0.0018 | $0.0204 |
| Smoke test, including the image builds | $0.0024 | $0.0213 | $0.0237 |
| **All Module 4 use so far** | | | **about $0.055 of the $5 monthly credit** |
