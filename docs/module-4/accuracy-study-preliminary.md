# Module 4 accuracy study: preliminary results (before hand labelling)

Run on 13 December 2026. The team's 10 clips (`samples/study/clip01` to `clip10`, 103 to 278 s, 3 noisy rooms) were transcribed once by each model on a Modal T4. Both transcripts of every clip then went through the app's own filler, repeat and pause rules:

- **whisper:** plain Whisper large-v3-turbo, through faster-whisper.
- **crisper:** CrisperWhisper turbo in verbatim mode, as the app runs it.

The hand labels (`clipNN.txt`, `clipNN.ref.txt`) don't exist yet, so this page compares the models **with each other**. That shows where they differ, but not which one is right. Only `python -m analysis.dev.study compare`, run after labelling, gives precision, recall, pace error and longest-pause error (spec 10.2). Its results go to `accuracy-study-results.md`. This page has numbers only.

Cost: about 3.5 GPU minutes for the 20 transcriptions, plus the one-off build of the plain-Whisper image.

## The one clip with a hand-made list

clip10 is the filler clip from the model benchmark. Its fillers were listed by hand (counts, no times): 22 fillers, of which 7 are um or uh.

| Through the app's rules | Fillers found (of 22) | um and uh found (of 7) | Extra |
| --- | --- | --- | --- |
| Plain Whisper | 5 (23%) | 0 | 1 |
| CrisperWhisper | 15 (68%) | 7 | 1 |

CrisperWhisper's 7 misses are all "so", "basically", "like" or "actually". The app's context rules don't count these words when they come mid-sentence or without a pause after them (spec 6.5), so the gap is in the rules rather than the model, and the full study will measure it. Plain Whisper misses those too, plus every um and uh.

## Model against model, all 10 clips

| Clip | Room | Planned fillers | Length (s) | Fillers: whisper / crisper | um, uh: whisper / crisper (both) | Repeats: w / c | Cut-offs: w / c | Pace wpm: w / c | Pauses ≥ 0.5 s: w / c | Longest pause s: w / c | Content words differing |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| clip01 | quiet | no | 122 | 6 / 22 | 6 / 17 (5) | 2 / 0 | 0 / 0 | 122 / 121 | 5 / 30 | 1.90 / 3.18 | 5.7% |
| clip02 | noisy | no | 130 | 2 / 5 | 0 / 4 (0) | 0 / 0 | 0 / 1 | 135 / 135 | 14 / 32 | 3.00 / 2.62 | 4.1% |
| clip03 | quiet | yes | 278 | 0 / 1 | 0 / 1 (0) | 0 / 3 | 0 / 5 | 119 / 120 | 30 / 77 | 13.22 / 13.56 | 5.5% |
| clip04 | quiet | no | 140 | 3 / 8 | 3 / 6 (3) | 0 / 1 | 0 / 2 | 119 / 119 | 4 / 37 | 2.30 / 2.76 | 2.2% |
| clip05 | quiet | yes | 177 | 0 / 3 | 0 / 2 (0) | 1 / 0 | 0 / 1 | 124 / 123 | 6 / 63 | 4.42 / 4.04 | 5.0% |
| clip06 | quiet | yes | 130 | 0 / 0 | 0 / 0 (0) | 0 / 0 | 0 / 5 | 84 / 85 | 13 / 38 | 15.60 / 7.10 | 4.9% |
| clip07 | noisy | no | 147 | 26 / 36 | 26 / 34 (24) | 6 / 3 | 0 / 5 | 131 / 128 | 1 / 42 | 3.42 / 2.66 | 3.2% |
| clip08 | noisy | yes | 131 | 0 / 2 | 0 / 2 (0) | 0 / 2 | 0 / 0 | 116 / 107 | 16 / 46 | 3.84 / 4.52 | 20.9% |
| clip09 | quiet | yes | 179 | 2 / 15 | 1 / 12 (1) | 0 / 1 | 0 / 0 | 123 / 124 | 8 / 57 | 3.50 / 3.12 | 2.2% |
| clip10 | quiet | yes | 104 | 6 / 16 | 0 / 7 (0) | 1 / 3 | 0 / 2 | 125 / 118 | 5 / 32 | 1.16 / 1.70 | 14.9% |
| **Total** | | | | **45 / 108** | **36 / 85 (33)** | **10 / 13** | **0 / 21** | | | | |

"Content words differing" is the word edit distance between the two transcripts' content words (fillers left out), as a share of CrisperWhisper's.

## What it shows so far

1. **Plain Whisper leaves out most "um" and "uh".** CrisperWhisper transcribed 85; plain Whisper has only 33 of those (39%). In quiet rooms it kept 9 of 45 (20%). The SRS reference \[8\] predicts this, and it is why the app uses CrisperWhisper. Whether each of CrisperWhisper's 85 is real is what the hand labels will check (filler precision).
2. **Plain Whisper hides pauses.** It finds 1 to 30 pauses of 0.5 s or more per clip, where CrisperWhisper finds 30 to 77, with the same words. Whisper's word timestamps stretch words across silences, so pause counts, pausing scores and hesitation pauses would all be wrong with it. The `P` labels will show how close CrisperWhisper's pauses are.
3. **Pace hardly depends on the model:** within 3 wpm on 8 clips. Pace counts content words, and the two models agree on 94 to 98% of them, except on clip08 and clip10.
4. **Cut-offs (false starts) come only from CrisperWhisper:** 21 against 0.
5. **Two clips to look at when labelling:**
   - **clip08** (noisy, other people talking): the models differ on 21% of words, and Whisper has 22 more words. One of them is probably transcribing the background voices.
   - **clip10:** the models differ on 15% of words.
6. **Long silences:** clip03 (13 s) and clip06 (7 to 16 s) have long silences inside the talk. If they are breaks in recording rather than real pauses, trim them or note it in the manifest, or they will dominate the longest-pause error.

## Still to do

The full study needs the hand labels for all 10 clips (guide: [accuracy-study.md](accuracy-study.md), sections 3 and 4):

- `samples/study/clipNN.txt`: Audacity labels for every filler (`F:`), repeat (`R:`), pause of 0.5 s or more (`P`), and `START` and `END`;
- `samples/study/clipNN.ref.txt`: what was said, with fillers in `{braces}`.

Then `python -m analysis.dev.study check` and `python -m analysis.dev.study compare`. Both transcripts of every clip are saved, so no more GPU time is needed.
