"""Turn source HTML into readable plain text. Stored source descriptions are left untouched."""
from __future__ import annotations

import re
import unicodedata
from html.parser import HTMLParser

# Tags that separate words; inline tags such as <b> must not add a space.
_BLOCK = {"address", "article", "blockquote", "br", "dd", "div", "dl", "dt", "h1", "h2", "h3", "h4", "h5", "h6",
          "hr", "li", "ol", "p", "pre", "section", "table", "td", "th", "tr", "ul"}
# Markup that survives one pass was entity-escaped by the source.
_ESCAPED_MARKUP = re.compile(r"</?(?:p|br|div|ul|ol|li|strong|em|b|i|span|a|h[1-6])(?:\s[^<>]*)?/?>", re.I)
# UTF-8 read as Windows-1252, for example "â€™" for an apostrophe or "Ã¼" for u-umlaut.
_MOJIBAKE = re.compile("\u00e2\u20ac|\u00c3[\u0080-\u00bf\u0152-\u2122]|\u00c2[\u00a0-\u00bf]")
_INVISIBLE = re.compile("[\u0000-\u0008\u000b-\u001f\u007f-\u009f\u200b-\u200f\ufeff]")


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            # Line breaks in HTML source are ordinary spaces.
            self.parts.append(data.replace("\r", " ").replace("\n", " ") if self.lasttag else data)


def _parse(value: str) -> str:
    parser = _Text()
    parser.feed(value)
    parser.close()
    return "".join(parser.parts)


def repair_encoding(value: str) -> str:
    """Undo a wrong-codec round trip, line by line, only where its tell-tale sequences appear."""
    def fix(line: str) -> str:
        if not _MOJIBAKE.search(line):
            return line
        try:
            return line.encode("cp1252").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            return line
    return "\n".join(fix(line) for line in value.split("\n"))


def to_readable_text(value: str | None) -> str:
    """One line per block (headings, list items, paragraphs)."""
    text = _parse(value or "")
    if _ESCAPED_MARKUP.search(text):
        text = _parse(text)
    text = re.sub("[\u2028\u2029\u000b\u000c\u0085]", "\n", text)
    text = _INVISIBLE.sub("", repair_encoding(text))
    text = unicodedata.normalize("NFC", text)
    lines = (" ".join(line.split()) for line in text.split("\n"))
    return "\n".join(line for line in lines if line)


def to_plain_text(value: str | None) -> str:
    return " ".join(to_readable_text(value).split())
