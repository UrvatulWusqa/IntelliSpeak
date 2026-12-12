# Module 4 accuracy study results (spec 10.2)

The hand-labelled comparison of the two models is written here by `python -m analysis.dev.study compare` once the labels exist (see accuracy-study.md).

The manifest's speaker and voice labels were unreliable, so they were excluded from the study.

## Weight sensitivity

Run 2026-12-13 with speech-v2.1 thresholds on 12 talks: the team's study clips and the two earlier sample talks. Subscores were measured once from the saved CrisperWhisper transcripts (CPU only, no GPU); only the weights change. Weights are pace / fluency / pausing / vocal variety, in points out of 100; "±10" moves one weight and rescales the other three to keep the total at 100. Kendall's tau-b compares each ranking with the current weights' ranking (1 = the same order). Rank 1 is the best score; ties share a rank. A talk's score can rise while its rank falls, when the talks around it rise more; the reasons compare each talk's subscore with the median of all talks. **The weights in the scoring file are unchanged.**

### Subscores (speech-v2.1)

| Talk | Pace | Fluency | Pausing | Vocal variety |
| --- | --- | --- | --- | --- |
| clip01 | 90 | 10 | 71 | 31 |
| clip02 | 89 | 84 | 100 | 39 |
| clip03 | 84 | 95 | 100 | 81 |
| clip04 | 75 | 72 | 100 | 60 |
| clip05 | 93 | 76 | 84 | 92 |
| clip06 | 0 | 92 | 73 | 87 |
| clip07 | 83 | 0 | 69 | 68 |
| clip08 | 57 | 90 | 74 | 46 |
| clip09 | 75 | 56 | 98 | 49 |
| clip10 | 87 | 33 | 100 | 27 |
| 2minVideo | 100 | 100 | 100 | 18 |
| 6minVideo | 94 | 92 | 85 | 94 |

### Scores and rank under each weight set

| Talk | current | equal | pace +10 | pace −10 | fluency +10 | fluency −10 | pausing +10 | pausing −10 | vocal variety +10 | vocal variety −10 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| *Weights* | 30/35/15/20 | 25/25/25/25 | 40/30/12.9/17.1 | 20/40/17.1/22.9 | 25.4/45/12.7/16.9 | 34.6/25/17.3/23.1 | 26.5/30.9/25/17.6 | 33.5/39.1/5/22.4 | 26.2/30.6/13.1/30 | 33.8/39.4/16.9/10 |
| clip01 | 47 (#12) | 50 (#12) | 53 (#11) | 41 (#12) | 42 (#11) | 53 (#12) | 50 (#12) | 45 (#12) | 45 (#12) | 49 (#11) |
| clip02 | 79 (#5) | 78 (#5) | 80 (#5) | 77 (#5) | 80 (#5) | 78 (#5) | 81 (#5) | 76 (#5) | 74 (#5) | 84 (#5) |
| clip03 | 90 (#2) | 90 (#2) | 89 (#2) | 90 (#2) | 90 (#2) | 89 (#2) | 91 (#1) | 88 (#2) | 89 (#2) | 91 (#3) |
| clip04 | 75 (#6) | 77 (#6) | 75 (#6) | 75 (#6) | 74 (#6) | 75 (#6) | 78 (#6) | 72 (#6) | 73 (#6) | 77 (#6) |
| clip05 | 86 (#3) | 86 (#3) | 87 (#3) | 84 (#3) | 84 (#4) | 87 (#3) | 85 (#4) | 86 (#3) | 86 (#3) | 85 (#4) |
| clip06 | 61 (#9) | 63 (#9) | 52 (#12) | 69 (#8) | 65 (#8) | 56 (#10) | 62 (#10) | 59 (#9) | 64 (#8) | 57 (#10) |
| clip07 | 49 (#11) | 55 (#11) | 54 (#10) | 44 (#11) | 41 (#12) | 56 (#10) | 51 (#11) | 46 (#11) | 51 (#11) | 46 (#12) |
| clip08 | 69 (#7) | 67 (#8) | 67 (#8) | 71 (#7) | 72 (#7) | 66 (#8) | 70 (#7) | 68 (#7) | 66 (#7) | 72 (#7) |
| clip09 | 67 (#8) | 70 (#7) | 68 (#7) | 65 (#9) | 65 (#8) | 68 (#7) | 70 (#7) | 63 (#8) | 64 (#8) | 69 (#8) |
| clip10 | 58 (#10) | 62 (#10) | 62 (#9) | 54 (#10) | 54 (#10) | 62 (#9) | 63 (#9) | 53 (#10) | 54 (#10) | 62 (#9) |
| 2minVideo | 84 (#4) | 80 (#4) | 86 (#4) | 81 (#4) | 86 (#3) | 81 (#4) | 86 (#3) | 82 (#4) | 75 (#4) | 92 (#1) |
| 6minVideo | 92 (#1) | 91 (#1) | 92 (#1) | 92 (#1) | 92 (#1) | 92 (#1) | 91 (#1) | 93 (#1) | 92 (#1) | 92 (#1) |
| *Kendall tau-b* | 1.00 | 0.97 | 0.88 | 0.97 | 0.93 | 0.93 | 0.92 | 1.00 | 0.99 | 0.87 |

### Talks that move 2 or more places

| Weight set | Talk | Rank (current → this set) | Why |
| --- | --- | --- | --- |
| pace +10 | clip06 | 9 → 12 | its pace (0) is below the median (85.5), and pace's weight goes from 30 to 40.0 (61 → 52) |
| vocal variety −10 | 2minVideo | 4 → 1 | its vocal variety (18) is below the median (54.5), and vocal variety's weight goes from 20 to 10.0 (84 → 92) |

### Summary

- Kendall tau-b against the current weights: 0.87 to 1.00.
- 7 of the 9 other weight sets move no talk by 2 or more places.
- Same rank under every set: clip02, clip04, 6minVideo.
- Largest score ranges across the sets: clip06 52 to 69; 2minVideo 75 to 92; clip07 41 to 56.
