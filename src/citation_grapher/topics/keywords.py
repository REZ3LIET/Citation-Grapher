"""Boolean keyword expressions for restricting discovery to relevant papers.

Grammar (operators must be UPPERCASE; lowercase "and"/"or"/"not" are words):

    expression := or_expr
    or_expr    := and_expr ( ("OR" | ",") and_expr )*
    and_expr   := unary ( "AND" unary | "NOT" unary )*      # "A NOT B" == A AND NOT B
    unary      := "NOT" unary | primary
    primary    := "(" expression ")" | term
    term       := '"quoted phrase"' | words up to the next operator, comma or parenthesis

Precedence is NOT > AND > OR (the comma is OR). Terms match case-insensitively on
whole words; hyphens, underscores and other punctuation count as spaces; the last
word may carry a plural "s"/"es"; a trailing "*" makes the last word a prefix.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


OPERATORS = {"AND", "OR", "NOT"}
SEARCH_PREFIX = 3  # letters that OpenAlex wants before a "*"
_NON_WORD = re.compile(r"[\W_]+", re.UNICODE)


class KeywordExpressionError(ValueError):
    def __init__(self, message: str, position: int):
        super().__init__(f"{message} (at character {position + 1})")
        self.message = message
        self.position = position


def normalize_text(text: str | None) -> str:
    """Casefold and turn every run of punctuation/whitespace into one space."""
    return _NON_WORD.sub(" ", (text or "").casefold()).strip()


def usable_abstract(abstract: str | None, min_words: int) -> bool:
    return len(normalize_text(abstract).split()) >= min_words


@dataclass(frozen=True)
class Term:
    label: str
    pattern: re.Pattern = field(compare=False, repr=False)


@dataclass(frozen=True)
class Node:
    op: str  # "term" | "and" | "or" | "not"
    children: tuple["Node", ...] = ()
    term: Term | None = None


@dataclass(frozen=True)
class _Token:
    kind: str  # "word" | "phrase" | "op" | "comma" | "lparen" | "rparen"
    value: str
    position: int


def _compile_term(raw: str, position: int) -> Term:
    wildcard = raw.rstrip().endswith("*")
    body = raw.rstrip()[:-1] if wildcard else raw
    if "*" in body:
        raise KeywordExpressionError("'*' is only allowed at the end of a term", position)
    words = normalize_text(body).split()
    if not words:
        raise KeywordExpressionError("A keyword must contain letters or digits", position)
    head = r" ".join(re.escape(word) for word in words[:-1])
    last = re.escape(words[-1]) + (r"\w*" if wildcard else r"(?:s|es)?")
    pattern = re.compile(r"(?<!\w)" + (head + " " if head else "") + last + r"(?!\w)", re.UNICODE)
    return Term(label=" ".join(words) + ("*" if wildcard else ""), pattern=pattern)


def _tokenize(text: str) -> list[_Token]:
    tokens: list[_Token] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace():
            index += 1
            continue
        if char in "(),":
            kind = {"(": "lparen", ")": "rparen", ",": "comma"}[char]
            tokens.append(_Token(kind, char, index))
            index += 1
            continue
        if char == '"':
            end = text.find('"', index + 1)
            if end == -1:
                raise KeywordExpressionError("Missing closing quote", index)
            tokens.append(_Token("phrase", text[index + 1:end], index))
            index = end + 1
            continue
        end = index
        while end < len(text) and not text[end].isspace() and text[end] not in '(),"':
            end += 1
        word = text[index:end]
        tokens.append(_Token("op" if word in OPERATORS else "word", word, index))
        index = end
    return tokens


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.tokens = _tokenize(text)
        self.index = 0

    def _peek(self) -> _Token | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def _end_position(self) -> int:
        return len(self.text.rstrip())

    def parse(self) -> Node:
        if not self.tokens:
            raise KeywordExpressionError("Enter at least one keyword", 0)
        node = self._or()
        token = self._peek()
        if token is not None:
            message = "Unexpected ')'" if token.kind == "rparen" else f"Unexpected '{token.value}'"
            raise KeywordExpressionError(message, token.position)
        return node

    def _or(self) -> Node:
        children = [self._and()]
        while (token := self._peek()) and (token.kind == "comma" or (token.kind == "op" and token.value == "OR")):
            self.index += 1
            children.append(self._and())
        return children[0] if len(children) == 1 else Node("or", tuple(children))

    def _and(self) -> Node:
        children = [self._unary()]
        while (token := self._peek()) and token.kind == "op" and token.value in {"AND", "NOT"}:
            self.index += 1
            operand = self._unary()
            children.append(Node("not", (operand,)) if token.value == "NOT" else operand)
        return children[0] if len(children) == 1 else Node("and", tuple(children))

    def _unary(self) -> Node:
        token = self._peek()
        if token is not None and token.kind == "op" and token.value == "NOT":
            self.index += 1
            return Node("not", (self._unary(),))
        return self._primary()

    def _primary(self) -> Node:
        token = self._peek()
        if token is None:
            raise KeywordExpressionError("Expected a keyword or '(' at the end", self._end_position())
        if token.kind == "lparen":
            self.index += 1
            if (inner := self._peek()) is not None and inner.kind == "rparen":
                raise KeywordExpressionError("Empty parentheses", token.position)
            node = self._or()
            closing = self._peek()
            if closing is None or closing.kind != "rparen":
                raise KeywordExpressionError("Missing closing ')'", token.position)
            self.index += 1
            return node
        if token.kind == "phrase":
            self.index += 1
            if not token.value.strip():
                raise KeywordExpressionError("Empty quoted phrase", token.position)
            return Node("term", term=_compile_term(token.value, token.position))
        if token.kind == "word":
            words = [token]
            self.index += 1
            while (nxt := self._peek()) is not None and nxt.kind == "word":
                words.append(nxt)
                self.index += 1
            raw = " ".join(item.value for item in words)
            return Node("term", term=_compile_term(raw, token.position))
        expected = "keyword" if token.kind != "rparen" else "keyword before ')'"
        raise KeywordExpressionError(f"Expected a {expected}, found '{token.value}'", token.position)


def _flatten(node: Node) -> Node:
    if node.op in {"and", "or"}:
        children: list[Node] = []
        for child in (_flatten(item) for item in node.children):
            children.extend(child.children if child.op == node.op else (child,))
        return Node(node.op, tuple(children))
    if node.op == "not":
        return Node("not", (_flatten(node.children[0]),))
    return node


def _term_group(node: Node) -> list[str] | None:
    if node.op == "term":
        return [node.term.label]
    if node.op == "or" and all(child.op == "term" for child in node.children):
        return [child.term.label for child in node.children]
    return None


def _explain(node: Node, nested: bool = False) -> str:
    group = _term_group(node)
    if node.op == "term":
        return node.term.label
    if group is not None:
        return f"any of [{', '.join(group)}]"
    if node.op == "not":
        inner = _term_group(node.children[0])
        if inner is not None:
            return f"none of [{', '.join(inner)}]"
        return f"NOT ({_explain(node.children[0], True)})"
    joiner = " AND " if node.op == "and" else " OR "
    text = joiner.join(_explain(child, True) for child in node.children)
    return f"({text})" if nested and node.op == "or" else text


@dataclass(frozen=True)
class KeywordMatch:
    status: str  # "matched" | "rejected" | "unchecked"
    matched_terms: list[str]
    fields: dict[str, list[str]]


class KeywordExpression:
    def __init__(self, source: str, root: Node):
        self.source = source
        self.root = root
        seen: dict[str, Term] = {}
        self._collect(root, seen)
        self._terms = seen

    def _collect(self, node: Node, seen: dict[str, Term]) -> None:
        if node.op == "term":
            seen.setdefault(node.term.label, node.term)
        for child in node.children:
            self._collect(child, seen)

    @property
    def terms(self) -> list[str]:
        return list(self._terms)

    @property
    def _groups(self) -> tuple[Node, ...]:
        """The parts that must all hold. A filter without AND is one group."""
        return self.root.children if self.root.op == "and" else (self.root,)

    @property
    def group_labels(self) -> list[str]:
        return [_explain(group) for group in self._groups]

    @property
    def group_terms(self) -> list[list[str]]:
        """The terms of each group, without those under a NOT."""
        def terms(node: Node) -> list[str]:
            if node.op == "term":
                return [node.term.label]
            return [] if node.op == "not" else [label for child in node.children for label in terms(child)]
        return [terms(group) for group in self._groups]

    def missing_groups(self, title: str | None, abstract: str | None) -> list[int]:
        """Numbers of the groups that a paper does not satisfy. Empty when it passes."""
        found = set(self.find_terms(title, abstract))
        return [number for number, group in enumerate(self._groups) if not self._evaluate(group, found)]

    def explain(self) -> str:
        return f"Keep papers that mention {_explain(self.root)}"

    def _evaluate(self, node: Node, found: set[str]) -> bool:
        if node.op == "term":
            return node.term.label in found
        if node.op == "not":
            return not self._evaluate(node.children[0], found)
        if node.op == "and":
            return all(self._evaluate(child, found) for child in node.children)
        return any(self._evaluate(child, found) for child in node.children)

    def find_terms(self, title: str | None, abstract: str | None) -> dict[str, list[str]]:
        texts = {"title": normalize_text(title), "abstract": normalize_text(abstract)}
        found: dict[str, list[str]] = {}
        for label, term in self._terms.items():
            places = [name for name, text in texts.items() if text and term.pattern.search(text)]
            if places:
                found[label] = places
        return found

    def matches_title(self, title: str | None) -> bool:
        """Whether the title alone passes. It has to contain a keyword, so a filter of only NOT never does."""
        found = {label for label, places in self.find_terms(title, None).items() if places}
        return bool(found) and self._evaluate(self.root, found)

    def match(self, title: str | None, abstract: str | None, min_abstract_words: int = 20) -> KeywordMatch:
        fields = self.find_terms(title, abstract)
        matched_terms = list(fields)
        if not usable_abstract(abstract, min_abstract_words):
            return KeywordMatch("unchecked", matched_terms, fields)
        status = "matched" if self._evaluate(self.root, set(fields)) else "rejected"
        return KeywordMatch(status, matched_terms, fields)


def term_pattern(text: str) -> re.Pattern:
    return _compile_term(text, 0).pattern


def _search_term(term: Term) -> str | None:
    words = term.label.removesuffix("*").split()
    if term.label.endswith("*"):
        if len(words[-1]) >= SEARCH_PREFIX:
            return f'"{" ".join(words)}*"'
        return f'"{" ".join(words[:-1])}"' if words[:-1] else None
    text = " ".join(words)
    forms = [text, *([] if text.endswith("s") else [f"{text}s"]), *([f"{text}es"] if re.search(r"(?:s|x|z|ch|sh|o)$", text) else [])]
    return " OR ".join(f'"{form}"' for form in forms)


def search_text(expression: KeywordExpression) -> str | None:
    """The filter as a question for OpenAlex (`title_and_abstract.search.exact`), or None if nothing of it fits.

    It may find too much, because every paper is checked again, but never too little. So NOT is left out, and a
    part that OpenAlex cannot search for no longer restricts the question.
    """
    def translate(node: Node) -> str | None:
        if node.op == "not":
            return None
        if node.op == "term":
            return _search_term(node.term)
        parts = [translate(child) for child in node.children]
        if node.op == "or":
            return None if None in parts else " OR ".join(dict.fromkeys(parts))
        return " AND ".join(f"({part})" for part in parts if part) or None
    return translate(expression.root)


def parse_expression(text: str) -> KeywordExpression:
    source = " ".join((text or "").split())
    if not source:
        raise KeywordExpressionError("Enter at least one keyword", 0)
    return KeywordExpression(source, _flatten(_Parser(text or "").parse()))


def match_paper(
    expression: KeywordExpression, title: str | None, abstract: str | None, min_abstract_words: int = 20,
) -> KeywordMatch:
    return expression.match(title, abstract, min_abstract_words)
