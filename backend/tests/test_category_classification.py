import csv
from collections import Counter
from pathlib import Path
from runpy import run_path

import pytest

from hyperstim_api.analysis import PIPELINE_DIR

classifier = run_path(str(PIPELINE_DIR / "63_classify_categories.py"))


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"title": "Phonics Lesson | Kids Songs"}, ("educational", ("educational",))),
        ({"title": "Phonics Song | Kids Videos"}, ("music", ("music", "educational"))),
        ({"title": "The Short Vowel Song"}, ("music", ("music", "educational"))),
        ({"title": "The Wheels on the Bus Song | Phonics Lessons"}, ("music", ("music",))),
        ({"title": "Learn the Alphabet | ABC Song"}, ("educational", ("educational",))),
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


def test_reviewed_category_accuracy() -> None:
    fixture_path = Path(__file__).with_name("fixtures") / "reviewed_video_categories.tsv"
    with fixture_path.open(encoding="utf-8", newline="") as fixture:
        rows = list(csv.DictReader(fixture, delimiter="\t"))

    assert Counter(row["sample_group"] for row in rows) == {
        "general": 75,
        "recent": 25,
        "gaming": 8,
        "switch": 10,
    }
    assert len({row["video_id"] for row in rows}) == len(rows)
    valid_categories = {"gaming", "music", "narrative", "play", "educational"}
    exact = 0
    core_count = 0
    for row in rows:
        labels = row["reviewed_categories"].split(";") if row["reviewed_categories"] else []
        expected = set(labels)
        assert len(labels) == len(expected) and expected <= valid_categories, row["video_id"]
        if row["sample_group"] in {"general", "recent"}:
            core_count += 1
            _, memberships = classifier["classify_memberships"]({"title": row["title"]})
            exact += set(memberships) == expected

    minimum_matches = 72  # PR #10's title-only exact agreement on the core review sample.
    assert exact >= minimum_matches, (
        f"Category classifier matched {exact}/{core_count} reviewed membership sets. "
        f"Expected at least {minimum_matches}/{core_count}."
    )
