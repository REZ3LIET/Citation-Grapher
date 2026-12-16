import pytest

from citation_grapher.topics.keywords import KeywordExpressionError, match_paper, normalize_text, parse_expression


USER_EXAMPLE = '(unlearning, attribution) AND ((llm, "large language model") NOT (vlm, mllm))'
FILLER = " ".join(["context"] * 25)


def abstract(text: str) -> str:
    return f"{text} {FILLER}"


def status(expression: str, title: str, body: str | None) -> str:
    return match_paper(parse_expression(expression), title, body).status


def test_user_example_parses_and_explains_in_plain_english():
    expr = parse_expression(USER_EXAMPLE)
    assert expr.terms == ["unlearning", "attribution", "llm", "large language model", "vlm", "mllm"]
    assert expr.explain() == (
        "Keep papers that mention any of [unlearning, attribution] AND "
        "any of [llm, large language model] AND none of [vlm, mllm]"
    )


@pytest.mark.parametrize("body, expected", [
    ("Machine unlearning for large language models.", "matched"),
    ("Data attribution in LLMs.", "matched"),
    ("Unlearning for LLM and VLM agents.", "rejected"),
    ("Unlearning in multimodal MLLMs only.", "rejected"),
    ("Large language model safety without forgetting.", "rejected"),
    ("Attribution graphs for convolutional networks.", "rejected"),
])
def test_user_example_matches_abstracts(body, expected):
    assert status(USER_EXAMPLE, "A paper", abstract(body)) == expected


def test_operator_precedence_not_and_or():
    # a OR (b AND (NOT c))
    expr = parse_expression("a OR b AND NOT c")
    assert expr.explain() == "Keep papers that mention a OR b AND none of [c]"
    assert status("alpha OR beta AND NOT gamma", "", abstract("alpha gamma")) == "matched"
    assert status("alpha OR beta AND NOT gamma", "", abstract("beta gamma")) == "rejected"
    assert status("alpha OR beta AND NOT gamma", "", abstract("beta")) == "matched"


def test_comma_and_or_keyword_are_equivalent():
    assert parse_expression("(a, b)").explain() == parse_expression("a OR b").explain()


def test_leading_not_and_binary_not():
    assert status("NOT survey", "", abstract("a new method")) == "matched"
    assert status("NOT survey", "", abstract("a survey of methods")) == "rejected"
    assert status("method NOT survey", "", abstract("a survey method")) == "rejected"


def test_lowercase_operators_are_words():
    expr = parse_expression("question and answering")
    assert expr.terms == ["question and answering"]
    assert status("question and answering", "", abstract("open question and answering systems")) == "matched"
    assert status("question and answering", "", abstract("question answering")) == "rejected"


def test_unquoted_multi_word_terms_inside_groups():
    expr = parse_expression("(large language model, foundation model) AND unlearning")
    assert expr.terms == ["large language model", "foundation model", "unlearning"]


@pytest.mark.parametrize("body, expected", [
    ("LLM editing", "matched"),
    ("llms are", "matched"),
    ("Illmatic album", "rejected"),
    ("LLM-based agents", "matched"),
])
def test_case_word_boundary_plural_and_punctuation(body, expected):
    assert status("llm", "", abstract(body)) == expected


def test_hyphen_space_and_underscore_are_equivalent():
    for body in ["large-language model", "large language-models", "large_language_model"]:
        assert status('"large language model"', "", abstract(body)) == "matched"


def test_plural_es_and_wildcard_prefix():
    assert status("approach", "", abstract("two approaches")) == "matched"
    assert status("unlearn*", "", abstract("unlearned weights")) == "matched"
    assert status("unlearn*", "", abstract("relearning weights")) == "rejected"
    assert parse_expression("unlearn*").terms == ["unlearn*"]


def test_title_counts_and_fields_are_reported():
    result = match_paper(parse_expression("unlearning AND llm"), "Unlearning", abstract("for LLMs"))
    assert result.status == "matched"
    assert result.fields == {"unlearning": ["title"], "llm": ["abstract"]}


def test_missing_or_short_abstract_is_unchecked():
    expr = parse_expression("unlearning")
    assert match_paper(expr, "Unlearning paper", None).status == "unchecked"
    short = match_paper(expr, "Unlearning paper", "too short to judge")
    assert short.status == "unchecked"
    assert short.matched_terms == ["unlearning"]
    assert match_paper(expr, "", "short", min_abstract_words=1).status == "rejected"


def test_nested_groups_flatten():
    expr = parse_expression("((a, b), (c, d)) AND (e AND (f))")
    assert expr.explain() == "Keep papers that mention any of [a, b, c, d] AND e AND f"


@pytest.mark.parametrize("text, message, position", [
    ("", "Enter at least one keyword", 0),
    ("   ", "Enter at least one keyword", 0),
    ("(a, b AND", "Expected a keyword", 9),
    ("(a, b", "Missing closing ')'", 0),
    ("a)", "Unexpected ')'", 1),
    ("()", "Empty parentheses", 0),
    ("a AND", "Expected a keyword", 5),
    ("AND a", "Expected a keyword, found 'AND'", 0),
    ('"unclosed', "Missing closing quote", 0),
    ('""', "Empty quoted phrase", 0),
    ("un*learn", "'*' is only allowed at the end", 0),
    ("a, , b", "Expected a keyword, found ','", 3),
    ("---", "must contain letters or digits", 0),
])
def test_errors_report_message_and_position(text, message, position):
    with pytest.raises(KeywordExpressionError) as caught:
        parse_expression(text)
    assert message in caught.value.message
    assert caught.value.position == position


def test_normalize_text():
    assert normalize_text("  GPT-4_based, LLMs! ") == "gpt 4 based llms"
    assert normalize_text(None) == ""
