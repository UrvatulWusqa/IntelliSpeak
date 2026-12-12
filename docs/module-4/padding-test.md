# Leading-silence test (Module 4, Phase 3)

**Question:** in the model benchmark, CrisperWhisper medium and large dropped the "um" at 0.0 s of the filler clip.
Does adding 0.5 s of silence before the audio help, without moving the word timestamps? (Times from the padded
run have the 0.5 s taken off before comparing.)

**Run:** 2026-12-08, Modal `dev`, one T4, CrisperWhisper 2.1.0 turbo (the chosen model), CTranslate2 float16.
Each clip was transcribed plain and padded in the same container
(`modal run --env dev modal_app/analysis_app.py::pad_check`). Numbers only; transcripts stay on the laptop.

| Clip | Words (plain / padded) | Matched words | Median shift (s) | Within 50 ms | 95th percentile shift (s) | Largest shift (s) | Fillers (plain / padded) | First word |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| fillers (1:44) | 224 / 226 | 223 | 0.00 | 92.8% | 0.06 | 0.70 | 7 / 7 | "um" at 0.02 s / 0.00 s |
| 2minVideo (1:53) | 225 / 225 | 224 | 0.00 | 89.3% | 0.11 | 0.80 | 0 / 0 | a word at 0.02 s / 0.00 s |
| 6minVideo (6:35) | 986 / 977 | 967 | 0.00 | 91.6% | 0.09 | 3.08 | 1 / 1 | a word at 0.58 s / 0.58 s |

Against the hand-made list for the filler clip (`samples/fillers.txt`), both runs found the same: all 7 um/uh and
all 22 listed fillers, with the same 2 extra.

**Control:** the plain run was identical to the benchmark run of the same clips (every word, every time), so turbo
is deterministic and all the differences above come from the padding.

**Decision: no padding** (`Transcriber.pad_s` stays 0). With turbo there's nothing to gain: it already hears the
"um" at the start. And the padding does move timestamps: 7 to 11% of words shift by more than 50 ms, by up to 3 s,
and the 6-minute clip lost 9 words. Moving the audio by 0.5 s moves the model's 30-second chunk boundaries, so
some chunks are decoded differently. The option is kept (tested, off) in case the model changes.
