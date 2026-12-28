"""Turn source HTML into readable plain text. Stored descriptions are left untouched."""
from __future__ import annotations

import re
from html.parser import HTMLParser

# Tags that separate words; inline tags such as <b> must not add a space.
_BLOCK = {"address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
          "hr", "li", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul"}
# Markup that survives one pass was entity-escaped by the source.
_ESCAPED_MARKUP = re.compile(r"</?(?:p|br|div|ul|ol|li|strong|em|b|i|span|a|h[1-6])(?:\s[^<>]*)?/?>", re.I)


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in _BLOCK:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in _BLOCK:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _parse(value: str) -> str:
    parser = _Text()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts)


def to_plain_text(value: str | None) -> str:
    text = _parse(value or "")
    if _ESCAPED_MARKUP.search(text):
        text = _parse(text)
    return " ".join(text.split())
