import pytest
from pydantic import ValidationError

from citation_grapher.schemas import RunCreate


def test_run_configuration_normalizes_and_validates():
    request = RunCreate(
        seeds=[" doi:one ", "doi:two", "doi:one"], keyword_expression="  graphs   AND (citation, reference) ",
        min_year=2020, max_year=2025,
    )
    assert request.seeds == ["doi:one", "doi:two"]
    assert request.keyword_expression == "graphs AND (citation, reference)"
    assert request.direction == "both"
    assert request.depth == 1
    assert (request.pause_at, request.max_papers) == (500, 1000)


def test_run_configuration_accepts_one_seed():
    request = RunCreate(
        seeds=["doi:one"], keyword_expression="graphs", min_year=2020, max_year=2025,
    )
    assert request.seeds == ["doi:one"]


@pytest.mark.parametrize("payload", [
    {"seeds": [], "keyword_expression": "topic", "min_year": 2020, "max_year": 2025},
    {"seeds": ["one", "two"], "keyword_expression": "", "min_year": 2020, "max_year": 2025},
    {"seeds": ["one", "two"], "keyword_expression": "(a, b AND", "min_year": 2020, "max_year": 2025},
    {"seeds": ["one", "two"], "min_year": 2020, "max_year": 2025},
    {"seeds": ["one", "two"], "keyword_expression": "topic", "min_year": 2026, "max_year": 2025},
    {"seeds": ["one", "two"], "keyword_expression": "topic", "min_year": 2020, "max_year": 2025, "depth": 4},
    {"seeds": ["one"], "keyword_expression": "topic", "min_year": 2020, "max_year": 2025, "pause_at": -1},
    {"seeds": ["one"], "keyword_expression": "topic", "min_year": 2020, "max_year": 2025, "max_papers": 0},
])
def test_invalid_run_configuration_is_rejected(payload):
    with pytest.raises(ValidationError):
        RunCreate(**payload)


def test_invalid_keyword_expression_error_names_the_position():
    with pytest.raises(ValidationError) as caught:
        RunCreate(seeds=["doi:one"], keyword_expression="(a, b", min_year=2020, max_year=2025)
    assert "Keyword filter: Missing closing ')' (at character 1)" in str(caught.value)
