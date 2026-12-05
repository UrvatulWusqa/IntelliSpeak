"""Which slides go with an image, and the token budget of the import script request (spec 7.2)."""

import io

from PIL import Image

from app.services.content import import_inputs as ii
from app.services.content.import_inputs import DeckSlide
from app.services.llm import prompts
from app.services.llm.gemini_gateway import ImagePart

LONG = "Psychological topics are sensitive and need a careful, data-backed approach with expert review"


def slide(position, blocks, *, visual=False, title="A title for the slide", notes=""):
    return DeckSlide(position, title, "", list(blocks), notes, visual)


def test_the_image_rule():
    assert ii.needs_image(slide(1, [LONG], visual=True))                       # a picture, chart or diagram
    assert ii.needs_image(slide(2, ["Three short words"], title="Hi"))         # under 15 words
    assert ii.needs_image(slide(3, ["01 Listen: voice"] * 4 + [LONG]))         # 4 short blocks
    assert not ii.needs_image(slide(4, [LONG, LONG]))                          # text says it all
    assert not ii.needs_image(slide(5, ["01 Listen: voice"] * 3 + [LONG]))     # only 3 short blocks
    # 12 words is not short.
    assert not ii.needs_image(slide(6, [" ".join(["word"] * 12)] * 4))


def test_only_slides_with_a_rendered_image_are_chosen():
    slides = [slide(1, ["Hi"]), slide(2, ["Hi"]), slide(3, [LONG])]
    assert ii.choose_images(slides, available={2, 3}, limit=20) == [2]


def test_the_per_deck_cap_keeps_the_slides_with_fewest_words():
    slides = [slide(i, [" ".join(["w"] * i)], title="") for i in range(1, 11)]   # i words each, all < 15
    assert ii.choose_images(slides, available=set(range(1, 11)), limit=3) == [1, 2, 3]
    assert ii.choose_images(slides, available=set(range(1, 11)), limit=0) == []


def test_tokens_are_characters_over_four_plus_a_fixed_cost_per_image():
    assert ii.estimate_tokens("x" * 40, "y" * 60, 0, 280) == 25
    label = len(prompts.IMAGE_LABEL) + 3
    assert ii.estimate_tokens("x" * 40, "y" * 60, 2, 280) == -(-(100 + 2 * label) // 4) + 560


def plan(slides, budget, *, images_max=20, per_image=280):
    budgets = [100] * len(slides)
    return ii.plan_request(slides, budgets, title="Deck", duration_min=8, profile=None,
                           available={s.position for s in slides}, images_max=images_max,
                           token_budget=budget, tokens_per_image=per_image)


def test_under_budget_everything_goes():
    slides = [slide(1, ["Hi"]), slide(2, ["Hi there friend"]), slide(3, [LONG])]
    out = plan(slides, 60000)
    assert out.images == [1, 2] and out.dropped == []
    assert out.cap == prompts.import_text_cap(3) and "(text shortened)" not in out.text
    assert out.estimate <= 60000


def test_over_budget_images_go_first_starting_with_the_wordiest_slide():
    slides = [slide(1, ["one"]), slide(2, ["one two three"]), slide(3, ["one two"])]
    full = plan(slides, 60000)
    # Room for one image less than chosen: the slide with the most words loses its image.
    out = plan(slides, full.estimate - 1)
    assert out.images == [1, 3] and out.dropped == [2]
    out = plan(slides, full.estimate - 2 * 280)
    assert out.images == [1] and out.dropped == [2, 3]


def test_with_no_images_left_the_text_is_cut_per_slide():
    slides = [slide(i, [LONG * 10], notes="n" * 2000) for i in range(1, 4)]
    roomy = plan(slides, 60000)
    out = plan(slides, roomy.estimate // 2)
    assert out.images == [] and out.cap < roomy.cap
    assert "(text shortened)" in out.text
    assert out.estimate <= roomy.estimate // 2


def test_text_is_never_cut_below_the_minimum():
    slides = [slide(i, [LONG * 10]) for i in range(1, 4)]
    out = plan(slides, 10)
    assert out.cap >= ii.MIN_TEXT_CAP and out.images == []


def test_contents_put_each_image_after_its_label():
    out = ii.contents("slides", [(2, b"png2"), (5, b"png5")])
    assert out == ["slides", "Image of slide 2:", ImagePart(b"png2"), "Image of slide 5:", ImagePart(b"png5")]
    assert ii.contents("slides", []) == ["slides"]


def png(width, height):
    out = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(out, "PNG")
    return out.getvalue()


def test_images_are_shrunk_to_1024_pixels_wide():
    assert Image.open(io.BytesIO(ii.downscale(png(1600, 900)))).size == (1024, 576)
    assert Image.open(io.BytesIO(ii.downscale(png(800, 450)))).size == (800, 450)


def test_deck_slides_prefer_the_extracted_text_and_fall_back_to_the_rows():
    rows = [{"position": 1, "title": "Row title", "bullets": ["Bullet"], "speaker_notes": "Row notes"},
            {"position": 2, "title": "Second", "bullets": ["B1", "B2"], "speaker_notes": ""}]
    extracted = [{"position": 1, "title": "Found", "kicker": "01 · INTRO", "blocks": ["a", "b", "c", "d", "e", "f"],
                  "body": "a\nb\nc\nd\ne\nf", "notes": "Found notes", "visual": True}]
    first, second = ii.deck_slides(extracted, rows)
    assert (first.title, first.kicker, first.blocks, first.notes, first.visual) == \
        ("Found", "01 · INTRO", ["a", "b", "c", "d", "e", "f"], "Found notes", True)
    assert (second.title, second.blocks, second.notes, second.visual) == ("Second", ["B1", "B2"], "", False)
    # An import analyzed before blocks existed has only a body.
    [old] = ii.deck_slides([{"position": 1, "title": "Old", "body": "x\ny", "notes": ""}], rows[:1])
    assert old.blocks == ["x", "y"]
