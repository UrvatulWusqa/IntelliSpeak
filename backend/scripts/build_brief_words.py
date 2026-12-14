"""Builds the bundled English word list for the brief checks (Module 2 FR2.2.1).

    python scripts/build_brief_words.py "C:/Program Files/LibreOffice/share/extensions/dict-en/en_US.dic"

Reads a SCOWL-based Hunspell en_US dictionary (LibreOffice ships one) and writes
its stems, lowercased and letters only, to app/services/content/brief_words/
english.txt and to the browser's copy in frontend/src/lib/briefWords/. Inflected
forms are matched by suffix stripping in brief_rules, not listed. The SCOWL
copyright and permission notice is in english-LICENSE.txt next to the list.
"""

import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGETS = [ROOT / "backend/app/services/content/brief_words", ROOT / "frontend/src/lib/briefWords"]
HEADER = ("# English stems from the SCOWL-based Hunspell en_US dictionary (size 60), lowercased, letters only.\n"
          "# Copyright 2000-2018 by Kevin Atkinson and others; see english-LICENSE.txt.\n"
          "# Built by backend/scripts/build_brief_words.py.\n")


def main(dic_path: str) -> None:
    lines = Path(dic_path).read_text("utf-8").splitlines()[1:]  # the first line is the entry count
    words = {stem.lower() for stem in (line.split("/")[0].strip() for line in lines) if re.fullmatch(r"[A-Za-z]{2,}", stem)}
    text = HEADER + "\n".join(sorted(words)) + "\n"
    for folder in TARGETS:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "english.txt").write_text(text, "utf-8", newline="\n")
    # The licence notice must travel with every copy of the list.
    shutil.copyfile(TARGETS[0] / "english-LICENSE.txt", TARGETS[1] / "english-LICENSE.txt")
    print(f"{len(words)} words written")


if __name__ == "__main__":
    main(sys.argv[1])
