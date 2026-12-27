"""Isolated WordprocessingML reader. Only bodies and style visibility, no Office or relationships."""

import io
import json
import re
import sys
from xml.etree import ElementTree as ET
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile

MAX_BYTES = 8_000_000
MAX_PACKET = 850_000
MAX_TEXT = 500_000
MAX_SLOTS = 10_000
MAX_BLOCKS = 20_000
MAX_CELLS = 64
MEMORY = 384 * 1024 * 1024
CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
NAMESPACES = (
    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}",
    "{http://purl.oclc.org/ooxml/wordprocessingml/main}",
)


class Invalid(ValueError):
    def __init__(self, code="word_invalid"):
        super().__init__(code)
        self.code = code


def _limits():
    if sys.platform == "win32":
        return
    import resource

    limits = [(resource.RLIMIT_CORE, 0), (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CPU, 6)]
    if sys.platform.startswith("linux"):
        limits.append((resource.RLIMIT_AS, MEMORY))
    for key, cap in limits:
        ends = resource.getrlimit(key)
        budget = min([cap, *[n for n in ends if n != resource.RLIM_INFINITY]])
        resource.setrlimit(key, (budget, budget))


class _Builder(ET.TreeBuilder):
    def __init__(self):
        super().__init__()
        self.nodes = self.depth = 0

    def doctype(self, *args):
        raise Invalid()

    def start(self, tag, attrs):
        self.nodes += 1
        self.depth += 1
        if self.nodes > 160000 or self.depth > 80 or len(attrs) > 100:
            raise Invalid("word_budget")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)


def _part(package, name, limit):
    try:
        item = package.getinfo(name)
    except KeyError:
        raise Invalid() from None
    if item.file_size > limit:
        raise Invalid("word_budget")
    with package.open(item) as handle:
        data = handle.read(limit + 1)
    if (
        len(data) != item.file_size
        or b"\0" in data
        or re.search(rb"<!DOCTYPE|<!ENTITY", data, re.I)
    ):
        raise Invalid()
    text = data.decode("utf-8-sig")
    decl = re.match(r"^<\?xml\b([^?]*)\?>", text)
    if decl and re.search(r"""encoding\s*=\s*['"](?!utf-?8['"])""", decl[1], re.I):
        raise Invalid()
    return ET.fromstring(text, parser=ET.XMLParser(target=_Builder()))


def _open(package):
    entries = package.infolist()
    if len(entries) > 512 or sum(it.file_size for it in entries) > 64_000_000:
        raise Invalid("word_budget")
    seen = set()
    for it in entries:
        path = it.orig_filename.casefold()
        if (
            path in seen
            or len(path) > 512
            or "\\" in path
            or ":" in path
            or "\0" in path
            or any(piece in {"", ".", ".."} for piece in path.removesuffix("/").split("/"))
            or it.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or it.flag_bits & 1
        ):
            raise Invalid()
        if path.endswith(("vbaproject.bin", "vbadata.xml")):
            raise Invalid("word_macro")
        seen.add(path)
    types = _part(package, "[Content_Types].xml", 256_000)
    if types.tag != "{http://schemas.openxmlformats.org/package/2006/content-types}Types":
        raise Invalid()
    if any(
        re.search(r"macroenabled|vbaproject|vbadata", child.get("ContentType", ""), re.I)
        for child in types
    ):
        raise Invalid("word_macro")
    if [i.get("ContentType") for i in types if i.get("PartName") == "/word/document.xml"] != [
        CONTENT_TYPE
    ]:
        raise Invalid()
    doc = _part(package, "word/document.xml", 8_000_000)
    ns = next((n for n in NAMESPACES if doc.tag == n + "document"), None)
    if not ns or len(doc.findall(ns + "body")) != 1:
        raise Invalid()
    style = _part(package, "word/styles.xml", 2_000_000) if "word/styles.xml" in seen else None
    if style is not None and style.tag != ns + "styles":
        raise Invalid()
    return doc.find(ns + "body"), ns, style


class Body:
    def __init__(self, ns, stylesheet):
        self.ns = ns
        self.warnings = set()
        self.hidden_styles = set()
        self.merged = set()
        self.paragraphs = self.tables = self.length = self.slots = 0
        self.blocks = []
        if stylesheet is not None:
            self.styles(stylesheet)

    def hidden(self, props):
        if props is None:
            return False
        ns = self.ns
        return any(
            item.tag in (ns + "vanish", ns + "webHidden", ns + "specVanish")
            and item.get(ns + "val", "1").lower() not in ("0", "false", "off")
            for item in props
        )

    def styles(self, sheet):
        ns = self.ns
        if self.hidden(sheet.find(f"{ns}docDefaults/{ns}rPrDefault/{ns}rPr")):
            raise Invalid("word_layout")
        parents = {}
        for node in sheet.findall(ns + "style"):
            code = node.get(ns + "styleId")
            if not code:
                continue
            base = node.find(ns + "basedOn")
            if base is not None:
                parents.setdefault(base.get(ns + "val"), set()).add(code)
            if self.hidden(node.find(ns + "rPr")):
                self.hidden_styles.add(code)
        queue = list(self.hidden_styles)
        while queue:
            for code in parents.get(queue.pop(), ()):
                if code not in self.hidden_styles:
                    self.hidden_styles.add(code)
                    queue.append(code)
        if any(
            node.get(ns + "styleId") in self.hidden_styles
            and node.get(ns + "default", "0").lower() not in ("0", "false", "off")
            for node in sheet.findall(ns + "style")
        ):
            raise Invalid("word_layout")

    def items(self, node, kinds):
        """Walk known inline and block wrappers. Never descend into drawings, properties or deleted text."""
        ns = self.ns
        for child in node:
            name = child.tag.removeprefix(ns)
            if name in kinds:
                yield child
            elif name in {
                "sdt",
                "sdtContent",
                "smartTag",
                "customXml",
                "dir",
                "bdo",
                "ins",
                "moveTo",
                "hyperlink",
                "fldSimple",
            }:
                flag = {
                    "hyperlink": "links",
                    "ins": "revisions",
                    "moveTo": "revisions",
                    "fldSimple": "fields",
                }.get(name)
                if flag:
                    self.warnings.add(flag)
                yield from self.items(child, kinds)
            elif name in {"del", "delText", "moveFrom"}:
                self.warnings.add("revisions")
            elif name in {"drawing", "object", "pict", "txbxContent"} or child.tag.endswith(
                "}AlternateContent"
            ):
                self.warnings.add("visuals")
            elif name in {
                "altChunk",
                "sym",
                "footnoteReference",
                "endnoteReference",
                "subDoc",
                "contentPart",
            } or child.tag.endswith("}oMath"):
                self.warnings.add("other")
            elif name in {"instrText", "fldChar"}:
                self.warnings.add("fields")

    def paragraph(self, p):
        ns = self.ns
        out = []
        style = p.find(f"{ns}pPr/{ns}pStyle")
        if style is not None and style.get(ns + "val") in self.hidden_styles:
            self.warnings.add("hidden")
            return ""
        if p.find(f"{ns}pPr/{ns}numPr") is not None:
            self.warnings.add("numbering")
        for run in self.items(p, {"r"}):
            style = run.find(f"{ns}rPr/{ns}rStyle")
            if self.hidden(run.find(ns + "rPr")) or (
                style is not None and style.get(ns + "val") in self.hidden_styles
            ):
                self.warnings.add("hidden")
                continue
            for token in self.items(run, {"t", "tab", "ptab", "br", "cr", "noBreakHyphen"}):
                kind = token.tag.removeprefix(ns)
                if kind == "t":
                    out.append(token.text or "")
                elif kind in {"tab", "ptab"}:
                    out.append("\t")
                elif kind == "noBreakHyphen":
                    out.append("-")
                elif token.get(ns + "type", "textWrapping") == "textWrapping":
                    out.append("\n")
        value = "".join(out).strip()
        self.length += len(value)
        if self.length > MAX_TEXT:
            raise Invalid("source_too_long")
        return value

    def append(self, block, slots):
        self.slots += slots
        if self.slots > MAX_SLOTS or len(self.blocks) >= MAX_BLOCKS:
            raise Invalid("source_too_long")
        self.blocks.append(block)

    def table(self, tbl):
        ns = self.ns
        self.tables += 1
        for row, tr in enumerate(self.items(tbl, {"tr"}), 1):
            if row > MAX_BLOCKS:
                raise Invalid("source_too_long")
            if tr.find(f"{ns}trPr/{ns}del") is not None:
                self.warnings.add("revisions")
                continue
            if any(tr.find(f"{ns}trPr/{ns}{k}") is not None for k in ("gridBefore", "gridAfter")):
                self.merged.add(self.tables)
            values = []
            for tc in self.items(tr, {"tc"}):
                if len(values) >= MAX_CELLS:
                    raise Invalid("word_layout")
                if any(
                    tc.find(f"{ns}tcPr/{ns}{k}") is not None
                    for k in ("gridSpan", "hMerge", "vMerge", "cellMerge")
                ):
                    self.merged.add(self.tables)
                if tc.find(f"{ns}tcPr/{ns}cellDel") is not None:
                    self.warnings.add("revisions")
                    values.append("")
                    continue
                pieces = []
                for item in self.items(tc, {"p", "tbl"}):
                    if item.tag == ns + "tbl":
                        raise Invalid("word_layout")
                    if part := self.paragraph(item):
                        pieces.append(part)
                values.append("\n".join(pieces))
            if any(values):
                self.append(
                    {"table": self.tables, "row": row, "cells": values},
                    sum(bool(v) for v in values),
                )

    def role(self, block):
        ns = self.ns
        props = block.find(ns + "pPr")
        if props is None:
            return None

        def val(tag):
            child = props.find(tag)
            return child.get(ns + "val", "") if child is not None else ""

        style = val(ns + "pStyle")
        level = val(ns + "outlineLvl")
        if re.fullmatch(
            r"(?i)(?:Heading|标题|標題)[ _-]*[1-9]|Title|Subtitle", style
        ) or re.fullmatch("[0-8]", level):
            return "heading"
        if re.fullmatch(r"[1-9]\d*", val(f"{ns}numPr/{ns}numId")) or re.fullmatch(
            "(?i)ListParagraph", style
        ):
            return "list"
        return None

    def parse(self, body):
        for block in self.items(body, {"p", "tbl"}):
            if block.tag == self.ns + "p":
                self.paragraphs += 1
                if value := self.paragraph(block):
                    role = self.role(block)
                    self.append(
                        {
                            "paragraph": self.paragraphs,
                            "text": value,
                            **({"role": role} if role else {}),
                        },
                        1,
                    )
            else:
                self.table(block)
            if self.paragraphs + self.tables > MAX_BLOCKS:
                raise Invalid("source_too_long")
        if not self.blocks or not any(
            ch.isalnum()
            for b in self.blocks
            for t in (b["cells"] if "cells" in b else [b["text"]])
            for ch in t
        ):
            raise Invalid("word_no_text")
        if "links" in self.warnings and self.length < 380:
            self.warnings.add("short_link")
        if self.merged:
            self.warnings.add("merged")
        return {
            "blocks": self.blocks,
            "warnings": sorted(self.warnings),
            "merged_tables": sorted(self.merged),
        }


def read_word(content):
    if len(content) > MAX_BYTES:
        raise Invalid("word_size")
    if not content.startswith(b"PK\x03\x04"):
        raise Invalid()
    try:
        with ZipFile(io.BytesIO(content)) as package:
            body, ns, styles = _open(package)
            return Body(ns, styles).parse(body)
    except (BadZipFile, UnicodeError, ET.ParseError):
        raise Invalid() from None


if __name__ == "__main__":
    try:
        _limits()
        result = read_word(sys.stdin.buffer.read(MAX_BYTES + 1))
        raw = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode()
        if len(raw) > MAX_PACKET:
            raw = b'{"error":"source_too_long"}'
    except Invalid as exc:
        raw = json.dumps({"error": exc.code}).encode()
    except MemoryError:
        raw = b'{"error":"word_budget"}'
    except Exception:
        raw = b'{"error":"word_invalid"}'
    sys.stdout.buffer.write(raw)
