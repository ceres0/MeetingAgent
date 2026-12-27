"""Per-plan pseudonyms and literal redaction. No persistent mapping or NER claims."""

import re
import unicodedata
from typing import Annotated

from pydantic import Field, StrictBool, model_validator

from meeting_agent.studio.commitments import is_placeholder
from meeting_agent.studio.gateway import AgentError
from meeting_agent.studio.records import printed_names
from meeting_agent.studio.speaker_headings import (
    extra_titles,
    label_ranges,
    printed_heading,
    repeat_label,
)
from meeting_agent.studio.transcript import Versioned

_CONTACT = re.compile(
    r"(?P<link>(?:(?:https?|ftps?|file)\s*[:：]\s*//|//(?=[\w.-]+[.][\w-]+)|www\.)[^\s<>\u3002\uff0c\uff1b\uff01\uff1f]*)"
    r"|(?P<email>[a-z0-9_.+\-]{1,96}@[a-z0-9.-]{1,190}\.[a-z]{2,40})"
    r"|(?P<mobile>(?<!\d)(?:\+?86[ -]?)?1[3-9]\d[ -]?\d{4}[ -]?\d{4}(?!\d))",
    re.IGNORECASE,
)
# Explicit account tokens are not proof of who spoke. Hide them without
# creating a reversible identity. Links and mail addresses take precedence.
_ACCOUNT = re.compile(
    r"<[@＠][^<>\s|]+(?:\|[^<>\r\n]*)?>"
    r"|(?<![a-zA-Z0-9_])[@＠](?:"
    r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*(?:/[a-zA-Z0-9_][a-zA-Z0-9_.-]*)?"
    r"(?:[@＠:][a-zA-Z0-9_-]+(?:\.[a-zA-Z0-9_-]+)+)?"
    r"|[\u3400-\u9fff]+)"
)


_HANDLE = re.compile(
    r"(?<![a-zA-Z0-9_@./%+\-])[@＠]([a-zA-Z0-9_][a-zA-Z0-9_.-]{2,62}[a-zA-Z0-9_])(?![a-zA-Z0-9_-])"
)


def _groups(turns):
    group = []
    for t in turns:
        if group and (
            t.get("char_start") is None
            or group[-1].get("char_end") != t.get("char_start")
            or group[-1].get("part") != t.get("part")
        ):
            yield group
            group = []
        group.append(t)
    if group:
        yield group


def _line(group):
    strings = []
    offsets = []
    cursor = 0
    for i, t in enumerate(group):
        if i and (group[i - 1].get("quote", "")[-1:].isspace() or t.get("quote", "")[:1].isspace()):
            strings.append(" ")
            cursor += 1
        offsets.append(cursor)
        strings.append(t["text"])
        cursor += len(t["text"])
    return "".join(strings), offsets


def _accounts(value):
    for m in _ACCOUNT.finditer(value):
        # Keep sentence-final punctuation attached to the surrounding text.
        yield m.start(), m.end() - int(m[0].endswith(".")), _REPLACEMENTS["account"]


# Repeated bare hosts are hidden only after a matching address appeared.
# Do not classify every build identifier, filename or version as a URL.
_HOST = re.compile(
    r"(?:(?:https?|ftps?)\s*[:：]\s*//|(?<!:)//|(?=www\.))"
    r"(?P<domain>(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63})",
    re.I,
)
_BARE_PATH = re.compile(r"(?::\d{1,5})?(?:[/?#][^\s<>。；，！？]*)?")
_ALIAS = re.compile(r"〔成员[A-Z]+〕")
_REPLACEMENTS = {
    "link": "〔链接〕",
    "account": "〔账号〕",
    "email": "〔邮箱〕",
    "mobile": "〔手机〕",
    "term": "〔已遮盖〕",
}


class MaskingOptions(Versioned):
    mask_sensitive: StrictBool = False
    private_terms: list[Annotated[str, Field(min_length=2, max_length=80)]] = Field(
        default_factory=list, max_length=24, repr=False
    )

    @model_validator(mode="after")
    def require_mask(self):
        if self.private_terms and not self.mask_sensitive:
            raise ValueError("private terms require masking")
        return self


def _letters(index):
    word = ""
    while index:
        index, n = divmod(index - 1, 26)
        word = chr(65 + n) + word
    return word


def _latin_token(c):
    return c.isascii() and (c.isalnum() or c == "_")


def _fold(char):
    return unicodedata.normalize("NFKC", char).casefold()


def for_masking(doc):
    """Consider original labels and local titles for redaction, never for model evidence."""
    if not doc.get("source_context"):
        return doc["turns"]
    return [
        *doc["turns"],
        *(
            {"text": v["text"], "part": v["part"]}
            for v in doc["source_context"]
            if v["kind"] in ("label", "section")
        ),
    ]


class DisclosureMask:
    """Map label references locally and apply longest literal matches in one pass."""

    def __init__(self, turns, question, draft, terms):
        self.trie = {}
        self.labels = {}
        self.reverse = {}
        self.crossing_refs = set()
        self.link_refs = set()
        self.account_refs = set()
        used = set(_ALIAS.findall(question + "\n" + draft))
        for t in turns:
            for v in (t.get("speaker"), t.get("original_speaker"), t["text"]):
                if v:
                    used.update(_ALIAS.findall(v))
        index = 0
        for t in turns:
            for name in (t.get("speaker"), t.get("original_speaker")):
                if not name or name in self.labels:
                    continue
                while True:
                    index += 1
                    token = "〔成员" + _letters(index) + "〕"
                    if token not in used:
                        break
                self.labels[name] = token
                # If a speaker label itself contains contact data, never
                # restore it as a generated owner or embed it into a draft.
                if t.get("source_line") and (len(name) < 2 or name.isdecimal()):
                    # Keep a display token for this heading. A single letter
                    # is too ambiguous for global replacement or restoration.
                    continue
                if not _CONTACT.search(name) and not _ACCOUNT.search(name):
                    self.reverse[token] = name
                self._insert(name, token, True)
        for t in turns:
            # An assignee named only by a tracker is not an authenticated
            # participant. Do not add a reversible alias for such a string.
            for name in printed_names(t):
                if name and name not in self.labels:
                    self._insert(name, _REPLACEMENTS["term"], True)
        for t in turns:
            for text in (t.get("quote"), t["text"]):
                name = printed_heading(text)
                if name and name not in self.labels and repeat_label(name):
                    self._insert(name, _REPLACEMENTS["term"], True)
        for name in extra_titles(turns):
            if name not in self.labels:
                self._insert(name, _REPLACEMENTS["term"], True)
        for line in (question + "\n" + draft).splitlines():
            if (name := printed_heading(line)) and name not in self.labels and repeat_label(name):
                self._insert(name, _REPLACEMENTS["term"], True)
        known = {v.casefold() for v in self.labels}
        # Repeated bare identifiers in this plan only. Keep existing speaker
        # alias mappings authoritative and never add accounts to reverse.
        names = set()
        for text in (question, draft, *self.labels, *(_line(g)[0] for g in _groups(turns))):
            if "@" in text or "＠" in text:
                for match in _HANDLE.finditer(text):
                    name = match[1].casefold()
                    if name not in known and not name.isdecimal():
                        names.add(name)
            for match in _HOST.finditer(text):
                domain = match["domain"]
                if len(domain) <= 253:
                    self._insert(domain, _REPLACEMENTS["link"], True)
        for name in sorted(names):
            self._insert(name, _REPLACEMENTS["account"], True)
        for term in terms:
            self._insert(term, _REPLACEMENTS["term"], False)

    def _insert(self, word, token, boundary):
        node = self.trie
        for ch in word:
            node = node.setdefault(_fold(ch), {})
        # Two display labels differing only in case must not imply the same person.
        if None in node and node[None][0] != token:
            node[None] = (_REPLACEMENTS["term"], False)
        else:
            node[None] = (token, boundary)

    def _word_spans(self, text):
        for i in range(len(text)):
            node = self.trie
            match = None
            j = i
            while j < len(text):
                node = node.get(_fold(text[j]))
                if not node:
                    break
                j += 1
                if None not in node:
                    continue
                token, boundary = node[None]
                if boundary and (
                    (i > 0 and _latin_token(text[i - 1]) and _latin_token(text[i]))
                    or (j < len(text) and _latin_token(text[j - 1]) and _latin_token(text[j]))
                ):
                    continue
                stop = _BARE_PATH.match(text, j).end() if token == _REPLACEMENTS["link"] else j
                match = i, stop, token
            if match:
                yield match

    def _spans(self, value):
        found = [(m.start(), m.end(), _REPLACEMENTS[m.lastgroup]) for m in _CONTACT.finditer(value)]
        found.extend(_accounts(value))
        found.extend((start, end, _REPLACEMENTS["term"]) for start, end in label_ranges(value))
        found.extend(self._word_spans(value))
        spans = []
        for start, end, token in sorted(found, key=lambda it: (it[0], -it[1])):
            if not spans or start >= spans[-1][1]:
                spans.append((start, end, token))
            elif end > spans[-1][1]:
                # A partial overlap cannot expose the tail of another protected term.
                spans[-1] = (spans[-1][0], end, _REPLACEMENTS["term"])
        return spans

    def text(self, value):
        parts = []
        offset = 0
        for start, end, token in self._spans(value):
            parts.extend((value[offset:start], token))
            offset = end
        parts.append(value[offset:])
        return "".join(parts)

    def _masked_line(self, group):
        # Long ASR rows can be split for presentation inside an address,
        # name or URL. Match the original contiguous line, preserve IDs, and
        # put a placeholder on both sides of a split protected value.
        full, offsets = _line(group)
        spans = iter(self._spans(full))
        span = next(spans, None)
        for turn, offset in zip(group, offsets, strict=True):
            limit = offset + len(turn["text"])
            parts = []
            while span and span[0] < limit:
                start, end, token = span
                if end > offset and (token == _REPLACEMENTS["link"] or "//" in full[start:end]):
                    self.link_refs.add(turn["id"])
                if end > offset and (
                    token == _REPLACEMENTS["account"]
                    or "@" in full[start:end]
                    or "＠" in full[start:end]
                ):
                    self.account_refs.add(turn["id"])
                if end > offset and (start < offset or end > limit):
                    # Derived snippets may omit the beginning of a protected
                    # value. Keep the owning refs, never the raw fragments.
                    self.crossing_refs.add(turn["id"])
                if end > offset:
                    parts.extend((full[offset : max(offset, start)], token))
                    offset = min(end, limit)
                if end > limit:
                    break
                span = next(spans, None)
            parts.append(full[offset:limit])
            yield {
                "id": turn["id"],
                "part": turn.get("part"),
                "speaker": self.labels.get(turn.get("speaker")),
                "text": "".join(parts),
            }

    def rows(self, turns):
        for group in _groups(turns):
            yield from self._masked_line(group)

    def turn(self, t):
        return next(self._masked_line([t]))

    def restore_item(self, item, masked, *, review=False):
        allowed = set()
        for key in item.get("refs", []):
            t = masked[key]
            allowed.update(_ALIAS.findall(t["text"]))
            if t.get("speaker"):
                allowed.add(t["speaker"])

        def restore(m):
            token = m.group()
            if token not in self.reverse:
                return token
            if token not in allowed:
                if review:
                    return "〔未核对成员〕"
                raise AgentError("invalid_citation")
            return self.reverse[token]

        # The original claim, its offsets and IDs must stay byte-for-byte intact.
        fields = ("suggestion", "reason") if review else ("text", "condition", "owner")
        for field in fields:
            value = item.get(field)
            if not value:
                continue
            if field == "owner" and (value not in self.reverse or value not in allowed):
                item[field] = None
                continue
            new = _ALIAS.sub(restore, value)
            if field == "owner" and is_placeholder(new):
                new = None
            cap = {
                "owner": 100,
                "text": 200 if "owner" in item else 800,
                "suggestion": 800,
                "reason": 600,
                "condition": 800,
            }[field]
            if new and len(new) > cap:
                raise AgentError("invalid_response")
            item[field] = new

    def restore(self, result, tool, masked):
        if tool == "verify":
            for row in result["lines"]:
                self.restore_item(row, masked, review=True)
        elif tool == "ask":
            for row in result["items"]:
                self.restore_item(row, masked)
        else:
            for rows in result.values():
                for row in rows:
                    self.restore_item(row, masked)
