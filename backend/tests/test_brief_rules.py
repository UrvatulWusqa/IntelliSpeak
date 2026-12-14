"""The brief rule checks (Module 2 FR2.2.1): app/services/content/brief_rules.py.

The shared cases in fixtures/brief_rules_cases.json are also run by the browser's
copy of the rules (frontend/src/lib/briefRules.test.js), and the rule values and
word lists are compared with that copy below, so the two can't drift apart.
"""

import json
import re
from pathlib import Path

import pytest

from app.services.content import brief_rules as rules
from app.services.content.brief_rules import check_audience_other, check_brief, check_topic

CASES = json.loads((Path(__file__).parent / "fixtures" / "brief_rules_cases.json").read_text("utf-8"))["cases"]
FRONTEND_RULES = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "briefRules.js"
FRONTEND_WORDS = FRONTEND_RULES.with_name("briefWords")


@pytest.mark.parametrize("case", CASES, ids=[c["why"] for c in CASES])
def test_shared_cases(case):
    found = {e.field: e.code for e in check_brief(case["topic"], case["audience"], case["audience_other"])}
    assert found == case["errors"]


def test_the_browser_uses_the_same_rule_values():
    source = FRONTEND_RULES.read_text("utf-8")
    block = re.search(r"export const BRIEF_RULES = (\{.*?\});", source, re.S).group(1)
    assert json.loads(block) == rules.RULES
    for name in ("KEYBOARD_ROWS", "KEYBOARD_WORDS"):
        assert re.search(rf"export const {name} = (\[.*?\]);", source, re.S), name
    rows = json.loads(re.search(r"export const KEYBOARD_ROWS = (\[.*?\]);", source, re.S).group(1))
    words = json.loads(re.search(r"export const KEYBOARD_WORDS = (\[.*?\]);", source, re.S).group(1))
    assert tuple(rows) == rules.KEYBOARD_ROWS and set(words) == rules.KEYBOARD_WORDS


@pytest.mark.parametrize("name", [*rules.WORD_LISTS, rules.STOPWORDS_FILE, "english-LICENSE.txt"])
def test_the_browser_has_the_same_word_lists(name):
    assert (FRONTEND_WORDS / name).read_bytes() == (rules.WORDS_DIR / name).read_bytes()


# -- the cases from the brief-validation fixes (must reject / must accept) ---------------

@pytest.mark.parametrize("topic", ["a123$ zdfsew", "asdf qwer", "zxcvb nmlk", "123 456", "!!! ???"])
def test_must_reject(topic):
    assert check_topic(topic) is not None


@pytest.mark.parametrize("topic", ["Climate change in Pakistan", "AI in healthcare", "COVID-19 vaccines",
                                   "Web 3.0 basics", "Pakistan ki maeeshat", "5G technology", "Mrs Dalloway",
                                   "Barack Obama", "Quaid-e-Azam", "Hunza valley", "Kubernetes Docker"])
def test_must_accept(topic):
    assert check_topic(topic) is None


# -- each rule on its own ---------------------------------------------------------------

@pytest.mark.parametrize("topic", [
    "The impact of social media on student mental health",
    "Climate change and farming in Sindh",
    "How to give a good presentation",
])
def test_valid_english_topics(topic):
    assert check_topic(topic) is None


@pytest.mark.parametrize("topic", [
    "Pakistan mein taleem ka nizam",
    "Mehngai aur aam aadmi",
    "Zindagi mein waqt ki ahmiyat",
    "Khwateen ki taleem aur moashra",
    "Dheere dheere chalna seekho",
])
def test_roman_urdu_topics_pass(topic):
    assert check_topic(topic) is None


@pytest.mark.parametrize("topic", ["asdfgh", "qwert yuiop", "zxcv bnm", "lkjhg poiuy", "dfgh jkl", "bcdfgh klmnp"])
def test_keyboard_mashing_is_gibberish(topic):
    assert check_topic(topic) == "topic_gibberish"


@pytest.mark.parametrize("topic", ["aaaaaa", "Sooooo good topic", "hahaha lol", "Noooo way out", "abcabcabc talk"])
def test_long_repeats(topic):
    assert check_topic(topic) == "topic_repeats"


@pytest.mark.parametrize("topic", ["12345 67890", "2024 2025 2026", "!!! ???", "## 100 %%"])
def test_numbers_or_symbols_only_need_words(topic):
    assert check_topic(topic) == "topic_needs_words"


def test_required_and_short_topics():
    assert check_topic("") == "topic_required" and check_topic("   ") == "topic_required"
    assert check_topic("Abc") == "topic_too_short" and check_topic("Hello") == "topic_needs_words"


def test_three_same_letters_and_doubles_are_fine():
    assert check_topic("Allah ki rehmat aur shukr") is None
    assert check_topic("Bookkeeping for small shops") is None  # oo, kk, ee: never 4 in a row
    assert check_topic("Mississippi river floods") is None


def test_one_odd_word_among_real_ones_is_fine():
    assert check_topic("Mrs Dalloway by Virginia Woolf") is None
    assert check_topic("Psst: secrets of marketing") is None
    assert check_topic("HTML and CSS basics") is None and check_topic("PTSD in soldiers") is None


def test_keyboard_runs():
    assert rules.keyboard_run("asdf") == (0, 4)
    assert rules.keyboard_run("liberty") == (4, 1)  # e-r-t-y: below the top row's 5
    assert rules.keyboard_run("fdsa") == (0, 4)  # backwards too
    assert rules.keyboard_run("sdsd") == (0, 2)  # back and forth is not a run


@pytest.mark.parametrize("other, code", [
    (None, "audience_other_required"), ("", "audience_other_required"), ("HR", "audience_other_length"),
    ("x" * 101, "audience_other_length"), ("123", "audience_other_invalid"), ("asdf", "audience_other_invalid"),
    ("aaaa", "audience_other_invalid"), ("Grade 9 students", None), ("Talaba aur asatiza", None), ("CEOs", None),
])
def test_custom_audience(other, code):
    assert check_audience_other("other", other) == code


def test_a_custom_audience_counts_only_for_other():
    assert check_audience_other("classmates", "asdf") is None
    assert check_brief("Climate change in Pakistan", "panel", None) == []


def test_every_code_has_a_message():
    from app.api.errors import MESSAGES

    codes = {c for case in CASES for c in case["errors"].values()}
    assert codes <= set(MESSAGES)
    assert "invalid_brief_limit" in MESSAGES


# -- tokens, word lists and letter sequences ---------------------------------------------

@pytest.mark.parametrize("token, kind", [
    ("climate", "word"), ("e-commerce", "word"), ("don't", "word"), ("Node.js", "word"), ("پاکستان", "word"),
    ("COVID-19", "technical"), ("5G", "technical"), ("MP3", "technical"), ("PM2.5", "technical"), ("B2B", "technical"),
    ("C++", "technical"), ("C#", "technical"), ("Web3", "technical"), ("IPv6", "technical"),
    ("3.0", "number"), ("2024", "number"), ("50%", "number"), ("21st", "number"), ("1990s", "number"), ("!!!", "number"),
    ("a123$", "junk"), ("x9!", "junk"), ("zdf3w", "junk"), ("abc$def", "junk"),
])
def test_token_kinds(token, kind):
    assert rules.token_kind(token) == kind


def test_punctuation_around_tokens_is_dropped():
    assert rules.tokens('"(AI)", ethics; and you!') == ["AI", "ethics", "and", "you"]


@pytest.mark.parametrize("word", ["vaccines", "basics", "running", "studies", "changed", "learning", "maeeshat", "pakistan"])
def test_listed_words_with_common_endings(word):
    assert rules.is_listed(word)


@pytest.mark.parametrize("word", ["zdfsew", "qwrtzp", "glorp"])
def test_made_up_words_are_not_listed(word):
    assert not rules.is_listed(word)


def test_letter_sequences_no_listed_word_has():
    assert rules.has_unseen_sequence("zdfsew") and not rules.has_unseen_sequence("dalloway")
    assert rules.is_mashed("zdfsew") and not rules.is_mashed("Dalloway") and not rules.is_mashed("PTSD")


def test_no_recognised_word_is_refused_only_with_a_made_up_word():
    assert check_topic("Dalloway zdfsew") == "topic_unrecognised"
    assert check_topic("Mrs Dalloway") is None  # names in neither list: the AI decides
    assert check_topic("what is the of") is None  # stopwords only: nothing made up
    assert check_topic("GPT-4 vs GPT-5") is None  # technical terms count
    assert check_topic("تعلیم کی اہمیت") is None  # another script: the AI decides


def test_listed_words_and_stopwords_never_look_made_up():
    assert not rules.is_mashed("Mrs") and not rules.is_mashed("rhythm") and rules.is_mashed("jkl")


def test_hyphenated_words_count_their_parts():
    assert check_topic("Quaid-e-Azam") is None and check_topic("Well-being") is None
    assert check_topic("e-commerce") == "topic_needs_words"


# -- the AI's suggestions --------------------------------------------------------------------

def test_suggestions_must_share_a_content_word_with_the_topic():
    kept = rules.related_suggestions("technology", [
        "How technology is changing education in Pakistan", "Technologies of tomorrow", "Why sleep matters",
        "The history of cricket", "technology", "How technology is changing education in Pakistan",
    ])
    assert kept == ["How technology is changing education in Pakistan", "Technologies of tomorrow"]


def test_stopwords_alone_do_not_make_a_suggestion_related():
    assert rules.related_suggestions("my project", ["My life in the city", "My final year project plan"]) == [
        "My final year project plan"]
    assert rules.related_suggestions("Hello how are you", ["How to manage stress", "Why sleep helps"]) == []
