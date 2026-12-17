"""Words that a filter may be missing, from papers that only one of its groups kept out.

A word is suggested for a group if it is much more common in the papers that fail only this group and are
linked to the search than in the other rejected papers. Whether it fits the topic is for people to judge.
"""

from __future__ import annotations

import re
from collections import Counter

from .topics import KeywordExpression
from .topics.keywords import normalize_text, term_pattern


MIN_PAPERS = 10  # fewer near misses say nothing
MIN_USES = 3
MIN_SHARE = 0.08  # of the near misses that use the word
MIN_LIFT = 2.0
SUGGESTED = 8
TYPICAL_SHARE, TYPICAL_LIFT = 0.02, 1.3  # for words in titles, which only sort a list and so may be less certain
# Authors also use these for the same thing, or for a kind of it. They are offered, never added.
OTHER_NAMES = {
    frozenset({"llm", "language model", "large language model"}): (
        "reasoning model", "lrm", "foundation model", "vision language model", "vlm", "multimodal language model", "mllm"),
}
STOPWORDS = set("""a about above across after again against all also although among an and any approach approaches are as at based
be because been before being between both but by can could demonstrate demonstrates did do does during each effective either
et al existing experiments extensive few first for framework from further furthermore given had has have having here how however
i if improve improved improves in including into is it its itself large learning less like many may method methods might model
models more moreover most much multiple new no nor not novel of often on one only or other our out over paper per
performance propose proposed proposes provide provides recent recently result results s second several show shows significant
significantly since so some state still study such t than that the their them then there these they this those three through
thus to two under up upon use used uses using via was we well were what when where whether which while who why will with
within without work works would yet you your achieve achieves across art code available dataset datasets task tasks data http
https com github www introduce introduces present presents key better e g""".split())


def _words(title: str | None, abstract: str | None) -> set[str]:
    """Single words, and pairs of words that stand next to each other."""
    result = set()
    for text in (title, abstract):
        for sentence in re.split(r"[.;:!?]\s", text or ""):
            words = normalize_text(sentence).split()
            useful = [len(word) > 2 and not word.isdigit() and word not in STOPWORDS for word in words]
            result |= {word for word, ok in zip(words, useful) if ok}
            # "model" says nothing alone, but it does in "reasoning model".
            result |= {f"{first} {second.replace('models', 'model')}" for first, second, ok, also in zip(words, words[1:], useful, useful[1:])
                       if ok and (also or second in ("model", "models"))}
    return result


def _is_part_of(expression: KeywordExpression):
    """Whether a word only repeats the filter: the near misses of one group are full of the words of the others."""
    parts = {part for term in expression.terms for part in term.split()}
    exact = {part for part in parts if not part.endswith("*")}
    stems = tuple(part[:-1] for part in parts if part.endswith("*"))
    return lambda word: word in exact or word.removesuffix("s") in exact or bool(stems) and word.startswith(stems)


def other_names(expression: KeywordExpression) -> list[dict]:
    """Usual other names for the terms of a group, if the filter lacks them."""
    result = []
    for number, terms in enumerate(expression.group_terms):
        for known, names in OTHER_NAMES.items():
            missing = [name for name in names if name not in expression.terms]
            if known & set(terms) and missing:
                result.append({"group": expression.group_labels[number], "number": number, "names": missing})
    return result


def typical_words(kept: list[str], rejected: list[str]) -> set[str]:
    """Words that titles of matching papers use more often than those of rejected ones."""
    def counted(titles):
        return Counter(word for title in titles for word in _words(title, None) if " " not in word)
    here, there = counted(kept), counted(rejected)
    return {word for word, uses in here.items() if rejected and uses >= max(MIN_USES, len(kept) * TYPICAL_SHARE)
            and uses / len(kept) >= TYPICAL_LIFT * (there[word] + 1) / (len(rejected) + 1)}


def title_words(title: str | None, wanted: set[str]) -> list[str]:
    return sorted(_words(title, None) & wanted)


def suggest_words(expression: KeywordExpression, rejected: list[dict], abstracts: dict[str, str]) -> list[dict]:
    """For each group of the filter, words of its near misses, and the words of other groups that they use."""
    repeats = _is_part_of(expression)
    papers = [item for item in rejected if item.get("missing") and item["id"] in abstracts]
    words = {item["id"]: _words(item["title"], abstracts[item["id"]]) for item in papers}
    names = {item["number"]: item["names"] for item in other_names(expression)}
    result = []
    for number, label in enumerate(expression.group_labels):
        near = [item for item in papers if item["missing"] == [number] and item["seed_links"]]
        ids = {item["id"] for item in near}
        others = [item for item in papers if item["id"] not in ids]
        texts = [normalize_text(f"{item['title']} . {abstracts[item['id']]}") for item in near]
        uses_of = {name: len([text for text in texts if term_pattern(name).search(text)]) for name in names.get(number, ())}
        known = sorted((item for item in uses_of.items() if item[1]), key=lambda item: -item[1])
        if len(near) < MIN_PAPERS or len(others) < MIN_PAPERS:
            if known:
                result.append({"group": label, "near_misses": len(near), "words": [], "words_of_other_groups": [],
                               "other_names": [{"word": name, "papers": uses} for name, uses in known]})
            continue
        here = Counter(word for item in near for word in words[item["id"]])
        there = Counter(word for item in others for word in words[item["id"]])
        found = []
        for word, uses in here.items():
            share = uses / len(near)
            lift = share / ((there[word] + 1) / (len(others) + 1))
            if uses < MIN_USES or share < MIN_SHARE or lift < MIN_LIFT \
                    or all(map(repeats, word.split())):
                continue
            found.append((uses * min(lift, 10), uses, word))
        found.sort(key=lambda item: (-item[0], item[2]))
        pairs = [item for item in found if " " in item[2]]
        chosen: list[tuple] = []
        for item in found:
            # "self consistency" says more than "consistency", when at least half of the uses are that.
            longer = next((pair for pair in pairs if item[2] in pair[2].split() and pair[1] * 2 >= item[1]), item)
            if not any(set(longer[2].split()) & set(other[2].split()) for other in chosen):
                chosen.append(longer)
            if len(chosen) == SUGGESTED:
                break
        own = Counter(term for item in near for term in expression.find_terms(item["title"], abstracts[item["id"]]))
        as_rows = lambda counted: [{"word": word, "papers": uses} for word, uses in counted]
        if chosen or known:
            result.append({"group": label, "near_misses": len(near), "words": as_rows((word, uses) for _, uses, word in chosen),
                           "words_of_other_groups": as_rows(own.most_common(3)), "other_names": as_rows(known)})
    return result
