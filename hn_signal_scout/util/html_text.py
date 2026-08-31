"""Convert the limited HTML used in HN comments to bounded plain text."""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser

_WHITESPACE = re.compile(r"[ \t\f\v]+")
_NEWLINES = re.compile(r"\n{3,}")


class _PlainTextParser(HTMLParser):
    _PARAGRAPH_TAGS = {"p", "pre", "blockquote"}
    _LINE_TAGS = {"li", "br"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag.lower() in self._PARAGRAPH_TAGS:
            self.parts.append("\n\n")
        elif tag.lower() in self._LINE_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self._PARAGRAPH_TAGS:
            self.parts.append("\n\n")
        elif tag.lower() in self._LINE_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        value = unescape("".join(self.parts)).replace("\r\n", "\n")
        lines = [_WHITESPACE.sub(" ", line).strip() for line in value.splitlines()]
        return _NEWLINES.sub("\n\n", "\n".join(lines)).strip()


def html_to_plain_text(value: str | None, *, limit: int | None = None) -> str:
    """Return safe plain text, optionally truncated without splitting metadata."""
    if not value:
        return ""
    parser = _PlainTextParser()
    parser.feed(value)
    parser.close()
    text = parser.text()
    if limit is None or len(text) <= limit:
        return text
    if limit <= 1:
        return text[:limit]
    return text[: limit - 1].rstrip() + "…"
