// The brief rule checks (Module 2 spec FR2.2.1), run as the user types.
//
// A copy of backend/app/services/content/brief_rules.py: the same values, the
// same checks, the same codes, and byte-identical word lists (./briefWords/,
// copies of the server's brief_words/). Both are run against one list of cases
// (backend/tests/fixtures/brief_rules_cases.json), and a backend test compares
// the values and lists below with the server's, so keep the three blocks as
// plain JSON. The server checks again; a brief blocked here is never sent.
//
// The word lists (about 420 KB) are loaded on demand: call loadBriefWords() and
// wait for it before checking a brief. If they fail to load or take longer than
// WORD_LISTS_TIMEOUT_MS, the checks that need them are skipped (the rest still
// run) and the server's checks decide; they are used as soon as they do arrive.

export const BRIEF_RULES = {
  "topic_min_chars": 5,
  "topic_max_chars": 200,
  "topic_min_words": 2,
  "audience_other_min_chars": 3,
  "audience_other_max_chars": 100,
  "notes_max_chars": 1000,
  "same_letter_run": 4,
  "repeat_group_times": 3,
  "keyboard_run": 4,
  "keyboard_run_top_row": 5,
  "keyboard_run_joined": 6,
  "consonant_run": 6,
  "no_vowel_letters": 3,
  "known_word_min_letters": 2,
  "letter_sequence_min_letters": 4,
  "stem_min_letters": 3
};

export const KEYBOARD_ROWS = ["qwertyuiop", "asdfghjkl", "zxcvbnm"];

// Real words made of a keyboard run.
export const KEYBOARD_WORDS = ["qwerty", "qwertz", "azerty"];

const R = BRIEF_RULES;
const KEYBOARD_WORD_SET = new Set(KEYBOARD_WORDS);
const VOWELS = new Set('aeiouy');
// Endings removed to find a listed word: [ending, what replaces it], tried in order.
const SUFFIXES = [
  ['s', ''], ['es', ''], ['ies', 'y'], ['ed', ''], ['ed', 'e'], ['ied', 'y'], ['ing', ''], ['ing', 'e'],
  ['er', ''], ['er', 'e'], ['ers', ''], ['ers', 'e'], ['est', ''], ['ly', ''], ['ily', 'y'], ['ness', ''],
  ['ment', ''], ['ments', ''], ['al', ''], ['ally', ''], ['ation', ''], ['ation', 'e'], ['ations', ''],
  ['ations', 'e'], ['ity', ''], ['ities', ''],
];
// Punctuation dropped from both ends of a token.
const EDGE_PUNCTUATION = new Set('"\'“”‘’()[]{}<>,.;:!?…«»');

const LETTER = /\p{L}/u;
const MARK = /\p{M}/u;
const SAME_LETTER = new RegExp(`(.)\\1{${R.same_letter_run - 1},}`, 'u');
const REPEATED_GROUP = new RegExp(`(.{2,3})\\1{${R.repeat_group_times - 1},}`, 'u');
const WORD_SHAPE = /^L[Lm]*(?:-L[Lm]*)*$/;
const NUMBER_WITH_ENDING = /^\d+(?:st|nd|rd|th|s|k|m|bn|x)$/i;
const CAPS_AND_DIGITS = /^(?=[A-Z0-9./-]*[A-Z])(?=[A-Z0-9./-]*\d)[A-Z0-9]+(?:[-./][A-Z0-9]+)*s?$/;
const CAPS_VERSION = /^[A-Z]{2,}[a-z]{1,2}\d{1,3}$/;
const LANGUAGE = /^[A-Za-z]{1,3}(?:\+\+|#)$/;
const WORD_AND_NUMBER = /^([A-Za-z]{2,})-?\d+(?:\.\d+)?$/;
const INNER_SEPARATORS = /['’.-]/;

// -- the word lists ------------------------------------------------------------------------

export const WORD_LISTS_TIMEOUT_MS = 5000;

let lists = null; // { words, stopwords, sequences }
let unavailable = false; // the lists didn't load: skip the checks that need them
let loading = null;

// Git may check the lists out with CRLF line ends on Windows; Python reads both too.
const readList = (text) => text.split(/\r?\n/).filter((line) => line && !line.startsWith('#'));

function importWordLists() {
  return Promise.all([
    import('./briefWords/english.txt?raw'),
    import('./briefWords/roman_urdu.txt?raw'),
    import('./briefWords/stopwords.txt?raw'),
  ]).then((modules) => modules.map((m) => m.default));
}

function buildLists([english, romanUrdu, stop]) {
  const words = new Set([...readList(english), ...readList(romanUrdu)]);
  const sequences = new Set();
  for (const word of words) {
    const padded = `^${word}$`;
    for (let i = 0; i < padded.length - 2; i += 1) sequences.add(padded.slice(i, i + 3));
  }
  return { words, stopwords: new Set(readList(stop)), sequences };
}

// 'ready', 'unavailable' (checking without the lists) or 'loading'.
export function briefWordsState() {
  if (lists) return 'ready';
  return unavailable ? 'unavailable' : 'loading';
}

// Resolves true once the lists are loaded, or false after an error or `timeoutMs`;
// the brief is then checked without them. `load` is for tests.
export function loadBriefWords({ timeoutMs = WORD_LISTS_TIMEOUT_MS, load = importWordLists } = {}) {
  if (lists) return Promise.resolve(true);
  loading ??= load().then((texts) => {
    lists = buildLists(texts);
    unavailable = false;
    return true;
  }, () => {
    loading = null; // a later call tries again
    return false;
  });
  const pending = loading;
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve(false), timeoutMs);
    pending.then((ok) => { clearTimeout(timer); resolve(ok); });
  }).then((ok) => {
    if (!lists) unavailable = true;
    return ok;
  });
}

// The lists, or null when they didn't load (the checks that need them are skipped).
function wordLists() {
  if (lists || unavailable) return lists;
  throw new Error('Call loadBriefWords() before checking a brief.');
}

// `word` (lowercase letters) or its stem with a common ending removed is in a word list.
export function isListed(word) {
  const { words } = wordLists() ?? { words: null };
  if (!words) return false;
  if (words.has(word)) return true;
  for (const [ending, replacement] of SUFFIXES) {
    if (word.endsWith(ending) && word.length - ending.length >= R.stem_min_letters) {
      const stem = word.slice(0, word.length - ending.length);
      if (words.has(stem + replacement)) return true;
      if (replacement === '' && stem.length >= 2 && stem.at(-1) === stem.at(-2) && words.has(stem.slice(0, -1))) {
        return true; // running -> run
      }
    }
  }
  return false;
}

// -- tokens -----------------------------------------------------------------------------------

function charClass(c) {
  if (LETTER.test(c)) return 'L';
  if (MARK.test(c)) return 'm';
  if (c >= '0' && c <= '9') return '9';
  if ('\'’-.'.includes(c)) return '-';
  return '?';
}

function stripEdges(token) {
  const chars = [...token];
  let start = 0;
  let end = chars.length;
  while (start < end && EDGE_PUNCTUATION.has(chars[start])) start += 1;
  while (end > start && EDGE_PUNCTUATION.has(chars[end - 1])) end -= 1;
  return chars.slice(start, end).join('');
}

export function tokens(text) {
  return text.split(/\s+/).map(stripEdges).filter(Boolean);
}

// "word", "technical", "number" or "junk" (see brief_rules.py).
export function tokenKind(token) {
  const shape = [...token].map(charClass).join('');
  if (!shape.includes('L')) return 'number';
  if (WORD_SHAPE.test(shape)) return 'word';
  if (NUMBER_WITH_ENDING.test(token)) return 'number';
  if (CAPS_AND_DIGITS.test(token) || CAPS_VERSION.test(token) || LANGUAGE.test(token)) return 'technical';
  const match = token.match(WORD_AND_NUMBER);
  if (match && (!wordLists() || isListed(match[1].toLowerCase()))) return 'technical';
  return 'junk';
}

const latin = (word) => [...word.toLowerCase()].filter((c) => c >= 'a' && c <= 'z').join('');
const letters = (word) => [...word].filter((c) => LETTER.test(c)).join('');

// -- mashing and repeats ------------------------------------------------------------------------

// The longest stretch of `text` that walks one way along `row`, key by key.
function longestRun(text, row) {
  let best = 0;
  for (const step of [1, -1]) {
    let run = 0;
    let prev = null;
    for (const c of text) {
      const here = row.indexOf(c);
      const before = prev === null ? -1 : row.indexOf(prev);
      if (here >= 0 && before >= 0 && here - before === step) run += 1;
      else run = here >= 0 ? 1 : 0;
      best = Math.max(best, run);
      prev = c;
    }
  }
  return best;
}

// [longest run on the top row, longest run on the two lower rows]
export function keyboardRun(text) {
  const top = longestRun(text, KEYBOARD_ROWS[0]);
  const lower = Math.max(...KEYBOARD_ROWS.slice(1).map((row) => longestRun(text, row)));
  return [top, lower];
}

function consonantRun(text) {
  let best = 0;
  let run = 0;
  for (const c of text) {
    run = VOWELS.has(c) ? 0 : run + 1;
    best = Math.max(best, run);
  }
  return best;
}

// A sequence of 3 letters (with ^ and $ for the ends) that no listed word has.
export function hasUnseenSequence(text) {
  if (!wordLists()) return false;
  const { sequences } = wordLists();
  const padded = `^${text}$`;
  for (let i = 0; i < padded.length - 2; i += 1) {
    if (!sequences.has(padded.slice(i, i + 3))) return true;
  }
  return false;
}

export function isMashed(word) {
  const text = latin(word);
  if (!text || KEYBOARD_WORD_SET.has(text)) return false;
  const known = wordLists();
  if (known && (known.stopwords.has(text) || isListed(text))) return false; // a listed word or "Mrs" is never made up
  const [top, lower] = keyboardRun(text);
  if (top >= R.keyboard_run_top_row || lower >= R.keyboard_run) return true;
  const alpha = letters(word);
  if (alpha === alpha.toUpperCase() && alpha !== alpha.toLowerCase()) return false; // an acronym such as HTML
  if (consonantRun(text) >= R.consonant_run) return true;
  if (text.length >= R.no_vowel_letters && ![...text].some((c) => VOWELS.has(c))) return true;
  return text.length >= R.letter_sequence_min_letters && text === alpha.toLowerCase()
    && !isListed(text) && hasUnseenSequence(text);
}

export function hasRepeats(token) {
  const text = letters(token.toLowerCase());
  return SAME_LETTER.test(text) || REPEATED_GROUP.test(text);
}

// A technical term, or a word with a part (between hyphens or apostrophes) that is
// listed and not a stopword. Words in another script (Urdu) count: the AI decides.
// How many words a token is: each part between hyphens with 2 or more letters
// ("Quaid-e-Azam" is 2, "e-commerce" is 1), at least 1. A technical term is 1.
function wordCount(token, kind) {
  if (kind !== 'word') return 1;
  const parts = token.split('-').filter((part) => letters(part).length >= R.known_word_min_letters).length;
  return Math.max(1, parts);
}

function isRecognised(token, kind) {
  if (kind === 'technical') return true;
  if (kind !== 'word') return false;
  if (!latin(token)) return true;
  if (!wordLists()) return true; // no lists: the server decides
  const { stopwords } = wordLists();
  return token.toLowerCase().split(INNER_SEPARATORS)
    .some((part) => part.length >= R.known_word_min_letters && !stopwords.has(part) && isListed(part));
}

function read(text) {
  const withLetters = tokens(text).map((t) => [t, tokenKind(t)]).filter(([, k]) => k !== 'number');
  const plain = withLetters.filter(([, k]) => k === 'word').map(([t]) => t);
  const mashed = withLetters.filter(([t, k]) => k === 'word' && isMashed(t)).length;
  const bad = mashed + withLetters.filter(([, k]) => k === 'junk').length;
  const joined = plain.map(latin).filter((w) => !KEYBOARD_WORD_SET.has(w)).join('');
  return {
    words: withLetters.filter(([, k]) => k === 'word' || k === 'technical')
      .reduce((n, [t, k]) => n + wordCount(t, k), 0),
    repeats: withLetters.some(([t]) => hasRepeats(t)),
    gibberish: withLetters.length > 0
      && (bad * 2 > withLetters.length || Math.max(...keyboardRun(joined)) >= R.keyboard_run_joined),
    recognised: withLetters.some(([t, k]) => isRecognised(t, k)),
    madeUp: mashed > 0,
  };
}

// -- the checks ---------------------------------------------------------------------------------

// Characters, not UTF-16 units, as Python counts them.
const length = (text) => [...text].length;

export function checkTopic(topic) {
  const text = (topic ?? '').trim();
  if (!text) return 'topic_required';
  if (length(text) < R.topic_min_chars) return 'topic_too_short';
  const reading = read(text);
  if (reading.repeats) return 'topic_repeats';
  if (reading.gibberish) return 'topic_gibberish';
  if (reading.words < R.topic_min_words) return 'topic_needs_words';
  if (!reading.recognised && reading.madeUp) return 'topic_unrecognised';
  return null;
}

export function checkAudienceOther(audience, audienceOther) {
  if (audience !== 'other') return null;
  const text = (audienceOther ?? '').trim();
  if (!text) return 'audience_other_required';
  const n = length(text);
  if (n < R.audience_other_min_chars || n > R.audience_other_max_chars) return 'audience_other_length';
  const reading = read(text);
  if (!reading.words || reading.repeats || reading.gibberish || (!reading.recognised && reading.madeUp)) {
    return 'audience_other_invalid';
  }
  return null;
}

// Every rule the brief breaks, topic first: [{ field, code }]. Empty when it can be sent.
export function checkBrief({ topic, audience, audience_other: audienceOther }) {
  const errors = [];
  const topicCode = checkTopic(topic);
  if (topicCode) errors.push({ field: 'topic', code: topicCode });
  const otherCode = checkAudienceOther(audience, audienceOther);
  if (otherCode) errors.push({ field: 'audience_other', code: otherCode });
  return errors;
}
