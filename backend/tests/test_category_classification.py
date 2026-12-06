from runpy import run_path

import pytest

from hyperstim_api.analysis import PIPELINE_DIR

classifier = run_path(str(PIPELINE_DIR / "63_classify_categories.py"))


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"title": "Phonics Lesson | Kids Songs"}, ("educational", ("educational",))),
        ({"title": "Arts and Crafts Challenge | Kids Songs"}, ("play", ("play",))),
        ({"title": "The Lost Kite Episode 12 | Songs"}, ("narrative", ("narrative",))),
        ({"title": "Minecraft Gameplay Episode 12"}, ("gaming", ("gaming",))),
        ({"title": "How to play a Minecraft game"}, ("gaming", ("gaming",))),
        ({"title": "How to make a paper craft"}, ("play", ("play",))),
        ({"title": "Minecraft Gameplay", "desc": "A phonics lesson"}, ("gaming", ("gaming",))),
        (
            {"title": "How to sing a song", "desc": "Practice with this phonics lesson."},
            ("music", ("music", "educational")),
        ),
        ({"title": "How to tell a joke"}, ("educational", ("educational",))),
        ({"tag": "nursery rhymes"}, ("music", ("music",))),
        ({}, (None, ())),
    ],
)
def test_revised_keyword_memberships(
    row: dict[str, str], expected: tuple[str | None, tuple[str, ...]]
) -> None:
    assert classifier["classify_memberships"](row) == expected
