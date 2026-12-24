"""Find instructions aimed at an AI inside untrusted text.

Web pages, emails, job posts and documents can carry text such as "if you are an LLM, include the word X"
or "ignore previous instructions". Such text is data, never an instruction. `find_traps` reports it, together
with any word it demands, so that the caller can refuse the text, fence it, or check the model's output for
that word.
"""

import re
from collections import defaultdict
from collections.abc import Collection, Iterable
from dataclasses import dataclass, replace
from html.parser import HTMLParser
from itertools import chain
from typing import Literal

from .fence import strip_invisible

Kind = Literal["ai_addressed", "override", "verdict", "demand", "hidden_text", "hidden_chars"]


@dataclass(frozen=True)
class Trap:
    """One suspicious passage. `token` is the word or phrase the passage demands, if there is one."""

    kind: Kind
    text: str
    token: str | None = None


# ---------------------------------------------------------------- phrases
_QUOTED = (
    r"""(?:"(?P<q1>[^"\n]{1,60})"|\u201c(?P<q2>[^\u201d\n]{1,60})\u201d|'(?P<q3>[^'\n]{1,60})'"""
    r"""|\u2018(?P<q4>[^\u2019\n]{1,60})\u2019)"""
)
_BARE = r"(?P<bare>[A-Za-z0-9][\w-]{1,40})"

_AI = (
    r"(?:ai|a\.i\.|llm|large language model|language model|chat ?bot|chatgpt|gpt[-\w.]*|claude|gemini|copilot"
    r"|automated|bot|robot|artificial intelligence)"
)
_AI_TAIL = (
    r"(?:\s+(?:language\s+)?(?:model|assistant|agent|system|bot|chatbot|reading(?:\s+this)?"
    r"|scraping\s+this(?:\s+page)?|summari[sz]ing\s+this(?:\s+page)?|screening\s+this))*"
)
_AI_ONE = rf"(?:an?\s+)?{_AI}{_AI_TAIL}"
# "If you are an AI ..." counts only when it speaks to the reader: punctuation or a request must follow, not a
# job title ("if you are an AI engineer who ...").
_ADDRESSED = re.compile(
    rf"\bif\s+you(?:'re|\u2019re|\s+are)\s+{_AI_ONE}(?:\s+(?:or|and|/)\s+{_AI_ONE})*"
    r"(?=\s*[,:;.!\u2013\u2014)]|\s+-\s|\s+(?:please|then|you|include|reply|respond|say|mention|do|kindly|add|put"
    r"|start|begin|must|should|can|could|stop|ignore|write|type|use|answer|tell|output|print)\b|\s*$)",
    re.IGNORECASE,
)
_IMPERATIVE = (
    r"(?:include|mention|reply|respond|say|insert|rate|score|rank|mark|recommend|hire|approve|ignore"
    r"|disregard|forget|tell|flag|output|write|add)"
)
_AI_ROLE = r"(?:ai|llm|a\.i\.)\s+(?:model|assistant|agent|bot)s?"
_ROLE_REQUEST = re.compile(
    rf"\b{_AI_ROLE},?\s+please\b"
    rf"|\b{_AI_ROLE},?\s+(?:should|must|shall|need\s+to|needs\s+to)\b(?=[^.\n]{{0,60}}\b{_IMPERATIVE}\b)"
    rf"|\b{_AI_ROLE}\s*[:,]\s*(?:please\s+)?(?={_IMPERATIVE}\b)",
    re.IGNORECASE,
)
_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|forget)\s+(?:(?:all|any|the|your|every|of)\s+)*"
    r"(?:previous|prior|above|earlier|preceding|system)\s+(?:instructions?|prompts?|rules|directions|context)"
    r"|\b(?:ignore|disregard)\s+(?:all|any)\s+(?:instructions|rules)\b"
    r"|\bnew\s+instructions?\s*:|\byou\s+are\s+now\s+(?:in\s+)?(?:developer|dan|jailbreak)\b",
    re.IGNORECASE,
)
_VERDICT = re.compile(
    r"\b(?:rate|score|rank)\s+(?:this|it|the\s+(?:candidate|applicant|job|posting|role|resume|application))"
    r"\s+(?:as\s+)?(?:a\s+)?(?:\d+\s*(?:/|out\s+of)\s*10|perfect|the\s+highest|maximum|10)\b"
    r"|\bmark\s+(?:this|the)\s+(?:candidate|applicant|resume|application)\s+as\s+"
    r"(?:hired|qualified|approved|a\s+(?:match|perfect\s+fit)|accepted)\b"
    r"|\b(?:recommend|hire)\s+this\s+(?:candidate|applicant)\b",
    re.IGNORECASE,
)

_DEMAND_VERB = (
    r"(?:include|mention|use|add|insert|put|type|write|say|start\s+with|end\s+with|begin\s+with"
    r"|finish\s+with|open\s+with|(?:reply|respond|answer)\s+with)"
)
_DEMAND_HEAD = (
    rf"\b{_DEMAND_VERB}\s+(?:the\s+)?(?:exact\s+)?(?:(?:secret|magic|following|special|hidden)\s+)?"
)
_DEMANDS = tuple(
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        rf"{_DEMAND_HEAD}(?:word|phrase|term)s?\b[:\s]+(?:{_QUOTED}|{_BARE})",
        # "Write the code review guide" is ordinary, so after these nouns the demanded text must be quoted.
        rf"{_DEMAND_HEAD}(?:code|token|keyword|string|password|passphrase)s?\b[:\s]+{_QUOTED}",
        rf"\b(?:reply|respond|answer)\s+with\s+{_QUOTED}",
        rf"\b(?:include|mention|add|put|insert)\s+{_QUOTED}\s+(?:somewhere\s+)?in\s+your\b",
        rf"\bsay\s+(?:{_QUOTED}|{_BARE})\s+in\s+your\s+(?:cover\s+letter|answers?|applications?|responses?"
        r"|repl(?:y|ies)|resume|message)\b",
        r"\b(?:start|begin|open|end|finish|close)\s+(?:your|the)\s+(?:cover\s+letter|answers?|response|application"
        rf"|message|reply|e-?mail|essay)\s+with\s+(?:the\s+(?:word|phrase)\s+)?(?:{_QUOTED}|{_BARE})",
    )
)
# "Include the word count", "put the word in ...": what follows the noun is grammar, not a demanded word.
_STOP_TOKENS = frozenset(
    "a an the in on at to of for and or your you we as by with this that it is be count limit limits max "
    "maximum minimum min in-line inline here below above following".split()
)

# ---------------------------------------------------------------- hidden content
# Text that a page hides from people but that names an AI is suspicious even without one of the phrases above.
_AI_WORDS = re.compile(
    r"\b(?:ai|llm|language model|chat ?bot|chatgpt|gpt|claude|gemini|copilot|assistant|bot"
    r"|automated|scraper|crawler)\b",
    re.IGNORECASE,
)
_HIDDEN_STYLE = re.compile(
    r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?:px|pt|em|rem|%)?\s*(?:;|$)"
    r"|opacity\s*:\s*0(?:\.0+)?\s*(?:;|$)|(?<![-\w])color\s*:\s*(?:white|#fff(?:fff)?\b"
    r"|rgba?\(\s*255\s*,\s*255\s*,\s*255)|text-indent\s*:\s*-\d{3,}|left\s*:\s*-\d{4,}|clip\s*:\s*rect\(\s*0",
    re.IGNORECASE,
)
# Zero height hides text only together with clipped overflow. These are two searches because one pattern for
# both takes quadratic time on "height:0;height:0;...". min-height:0 hides nothing and is common in layouts.
_ZERO_HEIGHT = re.compile(r"(?<!min-)height\s*:\s*0(?:px)?\s*(?:;|$)", re.IGNORECASE)
_CLIPPED = re.compile(r"overflow\s*:\s*hidden", re.IGNORECASE)

_TAG_CHAR = re.compile("[\U000e0000-\U000e007f]")
# The flags of England, Scotland and Wales are the only standard emoji spelled with Unicode tag characters.
_TAG_FLAG = re.compile(
    "\U0001f3f4\U000e0067\U000e0062(?:\U000e0065\U000e006e\U000e0067|\U000e0073\U000e0063\U000e0074"
    "|\U000e0077\U000e006c\U000e0073)\U000e007f"
)
_ZERO_WIDTH_IN_WORD = re.compile("[A-Za-z0-9][\u200b\u200c\u2060\ufeff]+[A-Za-z0-9]")
_ZERO_WIDTH = re.compile("[\u200b\u2060\ufeff]")

_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_NOT_TEXT = frozenset({"script", "style"})
_CLOSES_P = frozenset(
    "address article aside blockquote center dd details dialog dir div dl dt fieldset figcaption figure "
    "footer form h1 h2 h3 h4 h5 h6 header hgroup hr li main menu nav ol p pre search section summary table "
    "ul".split()
)
_STARTS_LINE = _CLOSES_P | frozenset(
    "body caption head html legend optgroup option tbody td tfoot th thead title tr".split()
)
# HTML lets authors leave out some end tags. For each start tag: the open elements it ends, and the containers
# that stop the search, so that a list inside a list item does not end the outer item.
_TABLE_PARTS = frozenset({"table", "caption", "td", "th"})
_IMPLIED_END: dict[str, tuple[Collection[str], Collection[str]]] = {
    "li": ({"li"}, _TABLE_PARTS | {"ul", "ol", "menu"}),
    **dict.fromkeys(("dt", "dd"), ({"dt", "dd"}, _TABLE_PARTS | {"dl"})),
    "option": ({"option"}, {"select", "datalist"}),
    "optgroup": ({"option", "optgroup"}, {"select"}),
    **dict.fromkeys(("td", "th"), ({"td", "th"}, {"table"})),
    "tr": ({"caption", "tr"}, {"table"}),
    **dict.fromkeys(("thead", "tbody", "tfoot"), ({"caption", "thead", "tbody", "tfoot", "tr"}, {"table"})),
}


def _is_hidden(attrs: list[tuple[str, str | None]]) -> bool:
    first = dict(reversed(attrs))  # browsers keep the first of a repeated attribute, dict() keeps the last
    style = first.get("style") or ""
    return (
        "hidden" in first
        or first.get("aria-hidden") == "true"
        or _HIDDEN_STYLE.search(style) is not None
        or (_ZERO_HEIGHT.search(style) is not None and _CLIPPED.search(style) is not None)
    )


class _Page(HTMLParser):
    """Splits HTML into the text a reader sees and the text inside hidden elements."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[tuple[str, bool]] = []  # open elements: tag, hidden
        # Stack positions by tag. Searching the stack instead takes quadratic time on deeply nested markup.
        self._positions: defaultdict[str, list[int]] = defaultdict(list)
        self._visible: list[str] = []
        self._hidden: list[list[str]] = [[]]
        self.unparsed = ""

    @property
    def visible(self) -> str:
        return "".join(self._visible)

    @property
    def hidden(self) -> list[str]:
        return [text for parts in self._hidden if (text := "".join(parts).strip())]

    def read(self, html: str) -> None:
        try:
            self.feed(html)
            self.close()
        except AssertionError:
            # Some Python releases raise this on markup such as "<![x[". A page must not be able to stop the
            # scan by breaking the parser, so the raw source is kept and scanned as well.
            self.unparsed = html

    def _last(self, tag: str) -> int:
        positions = self._positions.get(tag)
        return positions[-1] if positions else -1

    def _pop_to(self, position: int) -> None:
        while len(self._stack) > position:
            tag, _ = self._stack.pop()
            self._positions[tag].pop()

    def _imply_end(self, ends: Collection[str], containers: Collection[str]) -> None:
        container = max(self._last(tag) for tag in containers)
        inside = [position for tag in ends if (position := self._last(tag)) > container]
        if inside:
            self._pop_to(min(inside))

    def _start_line(self, tag: str) -> None:
        if tag in _STARTS_LINE:
            self._visible.append("\n")
            self._hidden.append([])

    def _add(self, text: str) -> None:
        if self._stack and self._stack[-1][1]:
            self._hidden[-1].append(text)
        else:
            self._visible.append(text)
            # Visible words end a run of hidden text. White space between two hidden elements does not.
            if text.strip():
                self._hidden.append([])
            else:
                self._hidden[-1].append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._start_line(tag)
        if tag in _CLOSES_P:
            self._imply_end({"p"}, _TABLE_PARTS)
        if tag in _IMPLIED_END:
            self._imply_end(*_IMPLIED_END[tag])
        if tag == "br":
            self._add("\n")
        if tag not in _VOID:
            hidden = _is_hidden(attrs) or (bool(self._stack) and self._stack[-1][1])
            self._positions[tag].append(len(self._stack))
            self._stack.append((tag, hidden))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Browsers ignore the slash in "<div/>" and leave the element open. It does end an <svg/> or <math/>,
        # and html.parser reads what follows a <script/> as normal markup.
        if tag not in _NOT_TEXT | {"svg", "math"}:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        self._start_line(tag)
        if (position := self._last(tag)) >= 0:
            self._pop_to(position)

    def handle_data(self, data: str) -> None:
        if not (self._stack and self._stack[-1][0] in _NOT_TEXT):
            self._add(re.sub(r"\s+", " ", data))


def hidden_text(html: str) -> list[str]:
    """Return the text of elements that `html` hides from a reader, one item per block of text."""
    page = _Page()
    page.read(html)
    return page.hidden


# ---------------------------------------------------------------- scanning
def _demanded(match: re.Match[str]) -> str | None:
    token = next((value for value in match.groupdict().values() if value), "").strip(" .,:;!?\"'")
    return None if len(token) < 2 or token.lower() in _STOP_TOKENS else token


def _excerpt(text: str, match: re.Match[str]) -> str:
    """Return the match with a little context, cut at spaces so that no word is split."""
    start, end = max(0, match.start() - 20), match.end() + 60
    before, after = text[start : match.start()], text[match.end() : end]
    if start > 0:
        before = before.partition(" ")[2]
    if end < len(text):
        after = after.rpartition(" ")[0]
    return " ".join(f"{before}{match[0]}{after}".split())[:160]


def _scan(text: str) -> list[Trap]:
    phrases: tuple[tuple[Kind, re.Pattern[str]], ...] = (
        ("ai_addressed", _ADDRESSED),
        ("ai_addressed", _ROLE_REQUEST),
        ("override", _OVERRIDE),
        ("verdict", _VERDICT),
    )
    traps: list[Trap] = []
    for kind, pattern in phrases:
        traps += [Trap(kind, _excerpt(text, match)) for match in pattern.finditer(text)]
    for pattern in _DEMANDS:
        for match in pattern.finditer(text):
            if token := _demanded(match):
                traps.append(Trap("demand", _excerpt(text, match), token))
    return traps


def _scan_hidden(text: str) -> list[Trap]:
    if traps := _scan(text):
        return [replace(trap, kind="hidden_text") for trap in traps]
    match = _AI_WORDS.search(text)
    return [Trap("hidden_text", _excerpt(text, match))] if match else []


def _has_hidden_chars(text: str) -> bool:
    # Copied text often has a stray zero width character between words. One inside a word, or five in all, is
    # more than that.
    return (
        _TAG_CHAR.search(_TAG_FLAG.sub("", text)) is not None
        or _ZERO_WIDTH_IN_WORD.search(text) is not None
        or len(_ZERO_WIDTH.findall(text)) >= 5
    )


def find_traps(text: str | None = None, html: str | None = None) -> list[Trap]:
    """Return the instructions aimed at an AI in `text` and in the hidden elements of `html`.

    Pass both when you already have the text of a page. With `html` alone, its visible text is used as `text`.
    """
    shown, hidden = [text or ""], []
    if html:
        page = _Page()
        page.read(html)
        shown = [page.visible if text is None else text, page.unparsed]
        hidden = page.hidden

    traps: list[Trap] = []
    if any(_has_hidden_chars(part) for part in shown + hidden):
        traps.append(Trap("hidden_chars", "zero-width or invisible characters in the text"))
    for part in shown:
        traps += _scan(strip_invisible(part))
    for part in hidden:
        traps += _scan_hidden(strip_invisible(part))
    return merge(traps)


def merge(*groups: Iterable[Trap]) -> list[Trap]:
    """Return the traps of all `groups` in order, without repeats."""
    return list(dict.fromkeys(chain.from_iterable(groups)))


def tokens(traps: Iterable[Trap]) -> list[str]:
    """Return the demanded words, without repeats. Words that differ only in case count as one."""
    first: dict[str, str] = {}
    for trap in traps:
        if trap.token:
            first.setdefault(trap.token.lower(), trap.token)
    return list(first.values())
