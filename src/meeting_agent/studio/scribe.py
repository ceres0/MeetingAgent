"""Read static, Scribe-style HTML minutes as text. No DOM, URLs or scripts."""

import re
from datetime import date
from html.parser import HTMLParser

from meeting_agent.schemas import TranscriptSegment

_KINDS = {"action", "resolution", "irc", "phone", "bot", "summary"}
_DROP = {
    "style",
    "script",
    "iframe",
    "nav",
    "svg",
    "template",
    "noscript",
    "form",
    "object",
    "canvas",
    "textarea",
    "button",
    "head",
    "aside",
    "footer",
    "video",
    "audio",
}
_VOID = {
    "wbr",
    "br",
    "hr",
    "img",
    "area",
    "input",
    "col",
    "embed",
    "track",
    "source",
    "meta",
    "link",
    "base",
    "param",
}
_MONTHS = (
    "january february march april may june july august september october november december".split()
)


def _date(title):
    match = re.fullmatch(r"([0-3]?\d) ([A-Za-z]+) (20\d\d)", title)
    if not match:
        return None
    try:
        word = match[2].casefold()
        month = next((n for n, m in enumerate(_MONTHS, 1) if word in {m, m[:3]}), None)
        return date(int(match[3]), month, int(match[1])) if month else None
    except ValueError:
        return None


def _text(parts):
    return " ".join("".join(parts).split())


class MinutesParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.hidden = 0
        self.capture = None
        self.chunks = []
        self.cite = []
        self.speaking = False
        self.active = False
        self.mains = 0
        self.container_depth = None
        self.angled = False
        self.topic = None
        self.title = None
        self.day = None
        self.transcript_pos = 0
        self.segments = []
        self.lines = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in _VOID:
            if not self.hidden and self.capture and tag == "br":
                self.chunks.append(" ")
            return
        hidden = bool(
            self.hidden
            or tag in _DROP
            or "hidden" in values
            or values.get("aria-hidden") == "true"
            or re.search(
                r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", values.get("style") or "", re.I
            )
        )
        if len(self.stack) > 96:
            raise ValueError("nested markup")
        self.stack.append((tag, hidden))
        if hidden:
            self.hidden += 1
            return
        if (tag == "main" and values.get("id") == "meeting") or (
            tag == "div" and (values.get("class") or "").split() == ["meeting"]
        ):
            self.container_depth = len(self.stack)
            self.active = True
            self.mains += 1
            if self.mains > 1:
                raise ValueError("multiple meetings")
        elif self.active and tag == "p" and set((values.get("class") or "").split()) & _KINDS:
            self._begin("p")
        elif self.active and tag == "h3":
            self._begin(tag)
        elif (tag in {"h1", "h2"} and any(t == "header" for t, _ in self.stack)) or (
            tag == "h2" and self.mains == 0
        ):
            self._begin(tag)
        elif (
            tag == "cite"
            and self.capture == "p"
            and not self.cite
            and _text(self.chunks) in {"", "<"}
        ):
            self.angled = _text(self.chunks) == "<"
            self.chunks = []
            self.speaking = True

    def _begin(self, tag):
        if self.capture:
            raise ValueError("ambiguous structure")
        self.capture = tag
        self.angled = False
        self.chunks = []
        self.cite = []
        self.speaking = False

    def handle_data(self, text):
        if not self.hidden and self.capture:
            (self.cite if self.speaking else self.chunks).append(text)

    def handle_endtag(self, tag):
        if tag in _VOID or not self.stack:
            return
        if self.stack[-1][0] != tag:
            # Allow omitted closing tags outside the transcript but do not
            # guess where an ignored subtree or an utterance ends.
            if self.active or self.capture or self.hidden:
                raise ValueError("unbalanced markup")
            return
        _, hidden = self.stack.pop()
        if hidden:
            self.hidden -= 1
            return
        if tag == "cite":
            self.speaking = False
        if self.container_depth == len(self.stack) + 1:
            self.active = False
            self.container_depth = None
        if tag != self.capture:
            return
        self.capture = None
        line = _text(self.chunks)
        if self.angled:
            line = line.removeprefix(">").lstrip()
        if not line:
            return
        if tag == "h1":
            self.title = line[:200]
        if tag == "h2" and not self.day:
            self.day = _date(line)
        if tag == "h3":
            self.topic = line[:160]
        if tag == "p":
            if len(self.segments) >= 10_000:
                raise ValueError("too many paragraphs")
            speaker = _text(self.cite).strip("<>：: ") or None
            if speaker and len(speaker) > 100:
                raise ValueError("invalid speaker")
            self.segments.append(
                TranscriptSegment(
                    char_start=self.transcript_pos,
                    char_end=self.transcript_pos + len(line),
                    speaker=speaker,
                    topic=self.topic,
                )
            )
            self.lines.append(line)
            self.topic = None
            self.transcript_pos += len(line) + 1


def read_minutes(text):
    parser = MinutesParser()
    parser.feed(text)
    parser.close()
    if parser.active or parser.mains != 1 or parser.capture:
        raise ValueError("unrecognized minutes")
    return parser
