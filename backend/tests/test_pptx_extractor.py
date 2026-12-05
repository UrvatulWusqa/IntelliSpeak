"""File checks and text extraction for imports (spec 6.7, 10.2 Import row)."""

import pytest

from app.services.content.pptx_extractor import (
    ImportRejected, body_lines, check_pptx, extract, hidden_flags, preview, slide_blocks, sniff,
)
from tests import pptx_factory as f


def rejected(fn, *args):
    with pytest.raises(ImportRejected) as exc:
        fn(*args)
    return exc.value


@pytest.fixture(scope="module")
def layout():
    return extract(check_pptx(f.layout_deck()))


def test_cards_are_read_one_card_at_a_time(layout):
    card = layout[0]
    assert card["title"] == "One support journey — with safety and consent throughout"
    assert card["kicker"] == "03 · PROPOSED SOLUTION & EFFECTIVENESS"
    assert card["blocks"] == [
        "01 Listen: English voice + optional camera",
        "02 Understand: Text, vocal and facial cues",
        "03 Context: Weighted fusion + Dual-RAG",
        "04 Respond: Guarded English reply + avatar",
        "05 Continue: Insights, wellness, therapist",
        f.BENEFIT,
    ]
    assert card["body"] == "\n".join(card["blocks"])
    assert "03 / 16" not in repr(card)                       # the page number is ignored
    assert card["notes"] == "Walk through the journey left to right."
    assert card["visual"] is False                           # the picture behind the text is decoration


def test_a_group_shape_is_one_block_and_footers_are_ignored(layout):
    group = layout[1]
    assert (group["title"], group["kicker"]) == ("How the signals combine", "")
    assert group["blocks"] == ["Voice: Speech is turned into text.", "Face: Blendshapes run on the phone."]
    assert "SRS Presentation" not in repr(group)


def test_a_title_placeholder_wins_and_each_bullet_is_a_block(layout):
    slide = layout[2]
    assert slide["title"] == "Why sleep matters"            # not the bigger "8 to 10 hours"
    assert slide["blocks"] == ["Teens need 8 to 10 hours", "Most get less", "8 to 10 hours"]


def test_loose_boxes_form_columns_read_left_to_right(layout):
    slide = layout[3]
    assert slide["title"] == "Before and after the study"
    assert slide["blocks"] == ["Before: Students slept 6 hours.", "After: They slept 7.5 hours."]


def test_pictures_and_charts_mark_a_slide_visual(layout):
    assert [s["visual"] for s in layout] == [False, False, False, False, True, True]
    assert (layout[4]["title"], layout[4]["blocks"]) == ("Context diagram", [])


def test_tables_keep_one_row_per_block_in_reading_order():
    slides = extract(check_pptx(f.rich_deck()))
    assert slides[0]["blocks"] == ["Teens need 8 to 10 hours", "Most get less"]     # whitespace collapsed
    assert slides[0]["notes"] == "Open with the question.\nThen the numbers."      # blank lines dropped
    assert slides[1]["title"] == "Survey results"
    # Placed top to bottom whatever order the shapes were added in; cells joined with " | ".
    assert slides[1]["blocks"] == [
        "Hours slept a night", "Group | Hours", "Year 9 | 7.1", "Year 12 |", "Source: class survey",
    ]
    # No title placeholder: the largest text near the top is the title; a group is one block.
    assert (slides[2]["title"], slides[2]["blocks"]) == ("What we can change", ["Left box · Right box"])
    assert slides[3] == {"position": 4, "title": "Questions?", "kicker": "", "blocks": [], "body": "",
                         "notes": "", "visual": False}


def test_a_kicker_needs_to_look_like_a_label():
    prs = f.new_deck()
    slide = prs.slides.add_slide(prs.slide_layouts[f.BLANK])
    f._text(slide.shapes, 0.8, 0.3, 11, 0.4, "We asked forty students how they sleep on school nights", 14)
    f._text(slide.shapes, 0.8, 0.8, 11, 0.8, "Most sleep less than they need", 30)
    import io
    out = io.BytesIO()
    prs.save(out)
    [only] = extract(check_pptx(out.getvalue()))
    assert only["title"] == "Most sleep less than they need"
    assert only["kicker"] == ""
    assert only["blocks"] == ["We asked forty students how they sleep on school nights"]


def test_long_fields_are_capped():
    prs = f.new_deck()
    f.add_text_slide(prs, "T" * 300, ["word " * 1000], notes="n" * 5000)
    import io
    out = io.BytesIO()
    prs.save(out)
    [slide] = extract(check_pptx(out.getvalue()))
    assert len(slide["title"]) == 150
    assert len(slide["body"]) <= 4000 and len(slide["notes"]) == 4000


def test_preview_shows_the_first_three_slides_blocks():
    slides = [{"position": i, "title": f"S{i}", "kicker": "K", "blocks": ["line one", "x" * 200] + ["b"] * 9,
               "body": "", "notes": ""} for i in range(1, 6)]
    out = preview(slides)
    assert [s["position"] for s in out] == [1, 2, 3]
    assert out[0]["kicker"] == "K" and out[0]["blocks"][0] == "line one"
    assert len(out[0]["blocks"]) == 8 and out[0]["more_blocks"] == 3
    assert len(out[0]["blocks"][1]) == 140 and out[0]["blocks"][1].endswith("…")


def test_slides_analyzed_before_blocks_existed_use_their_body():
    assert slide_blocks({"body": "a\n\nb"}) == ["a", "b"]
    assert preview([{"position": 1, "title": "T", "body": "a\nb", "notes": ""}])[0]["blocks"] == ["a", "b"]


def test_body_lines_drop_blanks():
    assert body_lines("a\n\n  \nb") == ["a", "b"]


@pytest.mark.parametrize("data, name, code", [
    (b"just some text, renamed", "notes.pptx", "file_type_invalid"),
    (f.simple_deck(1), "deck.key", "file_type_invalid"),
    (f.encrypted_pptx(), "secret.pptx", "file_encrypted"),
], ids=["renamed text file", "wrong extension", "password protected"])
def test_magic_bytes(data, name, code):
    assert rejected(sniff, data, name).code == code


def test_an_old_ppt_is_flagged_for_conversion():
    assert sniff(f.legacy_ppt(), "old.PPT") == "ole"
    assert sniff(f.simple_deck(1), "deck.pptx") == "zip"


@pytest.mark.parametrize("make", [f.zip_bomb, f.too_many_entries, f.without_presentation_xml],
                         ids=["zip bomb", "5,001 entries", "no presentation.xml"])
def test_unsafe_or_incomplete_zips_are_corrupt(make):
    assert rejected(check_pptx, make()).code == "file_corrupt"


def test_a_zip_that_is_not_a_deck_is_corrupt():
    import io
    import zipfile
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("ppt/presentation.xml", "not xml at all")
    assert rejected(check_pptx, out.getvalue()).code == "file_corrupt"


def test_sixty_slides_pass_and_sixty_one_do_not():
    assert len(check_pptx(f.deck_with_slides(60)).slides) == 60
    err = rejected(check_pptx, f.deck_with_slides(61))
    assert (err.code, err.extra) == ("too_many_slides", {"slide_count": 61})


def test_a_deck_with_no_text_is_refused():
    assert rejected(extract, check_pptx(f.textless_deck())).code == "no_text_found"


def test_external_entities_are_never_read(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET VALUE")
    try:
        slides = extract(check_pptx(f.external_entity_deck(str(secret))))
    except ImportRejected as exc:   # refusing the file is fine too
        assert exc.code in ("file_corrupt", "no_text_found")
        return
    assert "TOP SECRET" not in repr(slides)


def test_hidden_slides_are_flagged():
    assert hidden_flags(check_pptx(f.simple_deck(4, hidden=(2,)))) == [False, True, False, False]
