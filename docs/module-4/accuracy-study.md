# Module 4 accuracy study: how to record and label the clips

This study measures how well the speech analysis finds fillers, pauses and pace. It compares plain Whisper with CrisperWhisper on 10 short talks that we label by hand (spec 10.2). The results go in the evaluation chapter. They also tell us whether the scoring thresholds need adjusting, which would become `speech-v2`.

**What you do:** record 10 talks, mark the fillers, repeats and pauses in Audacity, and type what was said. **What the scripts do:** transcribe each clip with both models, run both through the app's own rules, and compare them with your labels.

Budget about 30 to 45 minutes of labelling per clip. Label carefully: the study is only as accurate as the labels.

## 1. Record

Record **10 talks of 2 to 3 minutes each**.

| Mix to aim for | Why |
| --- | --- |
| At least 4 different speakers | So the results aren't about one voice |
| Both lower and higher voices (for example 5 and 5) | Pitch tracking is checked on both |
| 3 or 4 talks with deliberate fillers ("um", "uh", "like", "you know", "so") | So there are enough fillers to measure recall |
| 3 talks in a noisy room (café, corridor, fan or music in the background) | The real-world case |
| The rest in a quiet room, spoken naturally | The normal case |

- **Topic:** anything you can talk about without reading, such as a project update, a hobby or a short lesson. Speak naturally: real pauses and restarts are what we want to measure.
- **Device:** a laptop or phone, held still, 30 to 50 cm from the mouth. MP4, MOV, M4A or WAV are all fine.
- **Consent:** each speaker agrees that the recording is used for the study. The recordings stay on our laptops (`backend/samples/` is never committed or uploaded, except to our Modal account for transcription), and we delete them when the project ends.
- **Names:** call the files `clip01` to `clip10`. Don't use speakers' names in file names.

## 2. Convert to the app's WAV

Put the recordings in `backend/samples/study/`, then from `backend/` convert each one:

```bash
python -m analysis.dev.to_wav samples/study/clip01.mp4 -o samples/study/clip01.wav
```

This makes the same 16 kHz mono WAV the browser uploads. Label the **WAV**, not the original, so the times match.

## 3. Label in Audacity

Open `clipNN.wav` in Audacity (free). Add a label track with **Tracks > Add New > Label Track**. To add a label, select a stretch of audio with the mouse, press **Ctrl+B** and type the label. For a point label, click without dragging, then press Ctrl+B.

Zoom in (**Ctrl+1**) and play small selections to place the edges accurately. Within about 0.1 s is good enough.

| Label | Where | Example |
| --- | --- | --- |
| `START` | A point where the **first word starts** | `START` |
| `END` | A point where the **last word ends** | `END` |
| `F:` + what was said | Over every **filler**, start to end | `F:um`, `F:uh`, `F:like`, `F:you know`, `F:so` |
| `R:` + the word | Over the **second copy** of a repeated word or phrase | `R:the` (for "the the"), `R:I think` |
| `P` | Over every **silence of 0.5 s or more** between two words, from the end of one word to the start of the next | `P` |

### Which words are fillers

Count a word as a filler when it adds nothing to the meaning:

- **Always fillers:** um, uh, er, ah, hmm, mm; Urdu matlab, yaani, acha when used as fillers.
- **Fillers only in this use:** "like" as padding ("it was, like, huge"), but not in "I would like to" or "it looks like rain". "You know", "I mean", "sort of" and "kind of" as padding, but not in "you know the answer". "So", "well", "okay", "right", "basically" and "actually" at the start of a sentence when they're just a run-up ("So, um, today…"), but not when they carry meaning ("so we cancelled it").

When you're unsure, label it and add a short note in `manifest.csv`. Consistency matters more than any single decision.

### Pauses

- Label **every** silence of 0.5 s or more, including the ones between sentences. Breaths count as silence.
- A filler splits a silence. "word … um … word" is up to two `P` labels with an `F:um` label between them, and each `P` must be 0.5 s or more on its own.
- To check a length, select the silence and read the selection length at the bottom of the window.

### Save the labels

**File > Export > Export Labels…**, saved as `samples/study/clipNN.txt`. It's a plain text file with one label per line.

## 4. Type what was said

Make `samples/study/clipNN.ref.txt` containing everything said, in order, with **every filler in curly braces**:

```text
So today I want to {um} talk about the the new timetable. {you know} It starts next week.
```

- Write repeated words as many times as they were said ("the the").
- Spell numbers the way they were said ("twenty twenty-six").
- The number of `{…}` fillers should match the number of `F:` labels; the check below warns when they don't.

This gives the hand word count for pace, and the word error rate.

## 5. Fill in the manifest

Create `samples/study/manifest.csv` with one row per clip. A template is in [accuracy-study-manifest.example.csv](accuracy-study-manifest.example.csv).

| Column | Values |
| --- | --- |
| `clip` | `clip01` … (the file name without `.wav`) |
| `speaker` | A code such as `S1`, `S2`, never a name |
| `voice` | `lower` or `higher` |
| `room` | `quiet` or `noisy` |
| `deliberate_fillers` | `yes` or `no` |
| `notes` | Anything unusual, such as unsure labels or a background noise |

## 6. Check, transcribe and compare

From `backend/`:

```bash
python -m analysis.dev.study check                                    # every file present and readable
modal run --env dev modal_app/study_app.py --only clip01              # one clip first, as a trial
modal run --env dev modal_app/study_app.py                            # the rest (finished clips are skipped)
python -m analysis.dev.study compare                                  # writes docs/module-4/accuracy-study-results.md
```

- **`check`** lists problems (a missing file, the wrong WAV format, a label it can't read) and notes (fewer than 10 clips, no noisy room, only one voice type). Fix the problems before transcribing.
- **Transcribing** uses our Modal credit: about 3 GPU minutes for all 10 clips (under $0.05), plus a one-off build of the plain-Whisper image. Each transcript is saved in `backend/analysis/dev/transcripts/` (git-ignored), and a clip that already has one is never sent again.
- **`compare`** runs on the laptop and costs nothing, so it can be rerun after fixing a label. It writes a results table with numbers only, which is safe to commit.

## 7. What the results show

| Measure | Meaning | Target (spec 10.2) |
| --- | --- | --- |
| Filler precision | Of the fillers a model found, the share that are real | |
| Filler recall | Of the real fillers, the share a model found | |
| Pace error | The app's words per minute against the hand count over the same span | Within 5% |
| Longest-pause error | The app's longest pause against the longest `P` label | Within 0.2 s |
| Repeat recall, pause precision and recall, word error rate | Supporting numbers | |

Both models' transcripts go through exactly the same filler, repeat and pause rules as the app. So the gap between the two columns is the effect of verbatim transcription: plain Whisper tends to leave fillers out, which shows up as low filler recall. A detection matches a label when the two overlap once each is widened by 0.25 s (0.15 s for pauses), one to one.

If a target is missed, or the scores look too strict or too lenient for the labelled talks, the thresholds in `backend/analysis/scoring/speech_v1_2.yaml` are adjusted and published as `speech-v2`.
