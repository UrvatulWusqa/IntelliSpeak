# Module 4 model benchmark (spec 10.3)

Run on 2026-12-07 in the Modal `dev` environment on one Tesla T4 per model (CrisperWhisper 2.1.0, CTranslate2 backend, float16). Wall time for the whole benchmark, models in parallel: 66.4 s. Numbers only: the transcripts stay on the laptop (git-ignored) for replay.

## Per model (one fresh container each)

| Model | Container start to call (s) | Model load (s) | Function time, all clips (s) | Busy GPU seconds (load + all clips) | Peak GPU memory (MiB) | Above baseline (MiB) |
| --- | --- | --- | --- | --- | --- | --- |
| medium | 1.6 | 7.8 | 23.0 | 22.9 | 2632 | 2196 |
| turbo | 0.500 | 9.4 | 21.3 | 21.2 | 2952 | 2516 |
| large | 1.7 | 10.1 | 47.1 | 47.1 | 4744 | 4308 |

## Per clip

| Model | Clip | Audio (s) | Transcribe (s) | Real-time factor | Projected for 10 min (s) | GPU s per cold run (load + transcribe + 60 s idle) | Words | Fillers | Filler words | Cut-offs | Events | Word agreement with large |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| medium | 2minVideo | 113.1 | 3.6 | 0.032 | 19.4 | 71.5 | 225 | 0 | none | 0 | 0 | 0.974 |
| medium | 6minVideo | 395.3 | 11.5 | 0.029 | 17.4 | 79.3 | 975 | 1 | uh 1 | 11 | 0 | 0.963 |
| turbo | 2minVideo | 113.1 | 3.2 | 0.029 | 17.2 | 72.6 | 225 | 0 | none | 0 | 0 | 0.974 |
| turbo | 6minVideo | 395.3 | 8.6 | 0.022 | 13.0 | 77.9 | 976 | 1 | uh 1 | 9 | 0 | 0.963 |
| large | 2minVideo | 113.1 | 5.7 | 0.050 | 30.0 | 75.7 | 229 | 0 | none | 0 | 0 | 1.0 |
| large | 6minVideo | 395.3 | 31.4 | 0.079 | 47.6 | 101.4 | 992 | 2 | uh 2 | 9 | 0 | 1.0 |

Notes:

- Real-time factor = transcription time / audio length; the 10-minute projection assumes it stays linear.
- GPU seconds per cold run add the 60 s `scaledown_window` a container stays up after a job; at about $0.59 per T4 hour this sets `MODAL_MONTHLY_RUN_LIMIT`.
- Fillers found are only a rough stand-in for accuracy. Word agreement compares content words with `large` (1.0 = identical); the accuracy study (10.2) measures real accuracy against hand transcripts.
- Peak memory is the whole device as NVML reports it, which includes the CUDA context.
## Caveats

- The long clip is 6.6 minutes, not the 10 minutes spec 10.3 asks for; the 10-minute column is a linear projection. Even `large`, the slowest, projects to under 1 minute, far inside the 3-minute limit.
- Both speakers are fluent (1 or 2 fillers in 8.5 minutes), so the filler counts don't separate the models. Recordings with more hesitation are needed for that, and the accuracy study (10.2) is what decides accuracy.
- CrisperWhisper's loop guard truncated a repetitive chunk twice on the long clip ("truncating at loop onset"); every transcript still covers the whole clip (largest silence between words 2.1 s), so no speech was lost.
- The 60 s idle time dominates GPU seconds per run (60 of the 72 to 101 s), so `scaledown_window` matters more for the monthly cap than the model choice.
- The RTX A1000 check (6 GB) is still to do with the local worker; `large` peaked at 4.7 GB on the T4 including the CUDA context.
