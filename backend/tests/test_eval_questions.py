"""The eval's question file and its model (no database)."""

import re

import pytest
from pydantic import ValidationError

from travel_guide.eval.questions import MAX_EXPECTED, Question, in_family, load_questions
from travel_guide.retrieve import MAX_RADIUS_KM, Near

SCORED = {
    "id": "polar-bears",
    "question": "Where can I see polar bears?",
    "group": "scored",
    "category": "activity",
    "expect_titles": ["Churchill"],
    "evidence": "polar bears?",
}


def test_packaged_questions_load_with_the_agreed_mix():
    questions = load_questions()
    groups = [q.group for q in questions]
    assert (groups.count("scored"), groups.count("regression"), groups.count("out_of_scope")) == (
        31,
        4,
        3,
    )


def test_a_scored_question_builds_retrieve_filters():
    q = Question(**SCORED, region="Toronto", listing_types=["eat"])
    assert q.filters == {
        "province": None,
        "region": "Toronto",
        "listing_types": ("eat",),
        "near": None,
    }
    near = Question(**SCORED, near={"lat": 51.2, "lon": -115.6, "radius_km": 25})
    assert near.filters["near"] == Near(51.2, -115.6, 25)


@pytest.mark.parametrize(
    "change",
    [
        {"id": "Polar Bears"},
        {"question": ""},
        {"group": "bonus"},
        {"province": "Ontaria"},
        {"province": "ontario"},  # spelled as stored, so filters compare exactly
        {"listing_types": ["museum"]},
        {"evidence": "polar ("},
        {"expect_listing": "[unclosed"},
        {"expect_titles": [f"Place {i}" for i in range(MAX_EXPECTED + 1)]},
        {"expect_titles": ["Churchill", "Churchill"]},
        {"expect_titles": []},
        {"evidence": None},
        {"near": {"lat": 51, "lon": -115, "radius_km": MAX_RADIUS_KM + 1}},
        {"near": {"lat": 91, "lon": -115, "radius_km": 10}},
        {"surprise": "field"},
    ],
)
def test_bad_questions_are_rejected(change):
    with pytest.raises(ValidationError):
        Question(**(SCORED | change))


def test_out_of_scope_questions_have_no_expectations():
    base = {"id": "out-nyc", "question": "New York?", "group": "out_of_scope", "category": "out"}
    assert Question(**base).expect_titles == ()
    with pytest.raises(ValidationError):
        Question(**base, expect_titles=["Toronto"])


def test_ids_must_be_unique():
    entry = '[[question]]\nid = "a"\nquestion = "q"\ngroup = "out_of_scope"\ncategory = "x"\n'
    assert len(load_questions(entry)) == 1
    with pytest.raises(ValueError, match="unique"):
        load_questions(entry * 2)


@pytest.mark.parametrize(
    ("title", "hit"),
    [
        ("Toronto", True),
        ("Toronto/Yonge-Dundas", True),
        ("Toronto Pearson International Airport", False),
    ],
)
def test_an_expected_title_covers_its_districts(title, hit):
    assert in_family("Toronto", title) is hit
    assert Question(**(SCORED | {"expect_titles": ["Toronto"]})).expects(title) is hit


def test_a_single_bracket_table_is_reported_plainly():
    with pytest.raises(ValueError, match=r"\[\[question\]\]"):
        load_questions('[question]\nid = "a"\n')


def test_packaged_evidence_patterns_need_whole_words():
    # "ski" must not match "skill", "bus" not "business", "road" not "railroad".
    patterns = [re.compile(q.evidence, re.IGNORECASE) for q in load_questions() if q.evidence]
    for word in ["skill", "business", "training", "railroad", "familiar", "asking"]:
        assert not [p.pattern for p in patterns if p.search(word)], word
