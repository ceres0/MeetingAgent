"""Small, auditable proofs for independently supported propositions.

The safe path accepts a complete declarative sentence or an independently
asserted first clause before a later hypothetical. A substring is insufficient.
The exact source positions remain in the source's original code points.
"""

import re
from dataclasses import dataclass

from meeting_agent.studio import participant_evidence as roles

SEGMENT = re.compile(r"[^。！？!?\n]+[。！？!?]?")
GREETING = re.compile(r"^(?:尊敬的?)?(?:投资者|股东)?(?:朋友)?(?:您好|你好|大家好)[!.,。\s]*")
SUSPEND = re.compile(
    "但|除非|只是|撤回|更正|应为|改为|改成|并非|才行|才可|才会|仅限|作废|纠正|例外|不属实|不准确|尚需|还需|仍需|仅为|原因是"
)
PENDING = re.compile("暂未|目前|当前|现阶段|截至目前|迄今|现在|近期")
FUTURE = re.compile(
    r"^(?:后续|今后|未来|以后|将来|下一步|日后|届时)?(?:如果|假使|如有|若(?!干)|一旦|倘若|如未来|如后续)"
)
DENIED = re.compile(
    "暂无|暂时没有|尚无|尚未|目前没有|目前无|目前未|还没有|暂未|并无|没有|未有|并未|现无|当前无"
)
CONTINUES = re.compile(
    "^(?:此外|同时|而且|另外|并|随后|但|此|这|其中|上述|其他|其次|也|届时|其余|相关|该|则|故|以此|对此)|(?:以上|如下|同上|分别为|分别是)$"
)
AMBIGUOUS = re.compile(
    "如果|倘若|前提|除非|假如|除外|一旦|若(?!干)|只要|或者|不得|原本|今后|应当|举例|据称|外界|质疑|是否|能否|请问|[?？]"
)
ROLE_SPLIT = re.compile(
    "子公司|分公司|并购|股东|客户|供应商|集团|实际控制人|上市公司|参股|控股|对方|政府|行业|市场|母公司|持股|负责人|生产商|收购|协议"
)
COMMA = re.compile(r"[,，]")


@dataclass(frozen=True)
class Support:
    ref: str
    start: int
    end: int

    def public(self):
        return {
            "ref": self.ref,
            "start": self.start,
            "end": self.end,
            "kind": "anchor",
            "cited": True,
        }


def plain(s):
    return roles.norm(s).strip().strip("。;! ")


def is_question(t):
    return plain(t.get("speaker") or "") in {
        "提问方",
        "提问人",
        "问方",
        "投资者问",
        "提问",
        "问题",
        "主持人提问",
        "问",
        "q",
    } or t["text"].strip().endswith(("?", "？"))


def cited_rows(local, refs):
    if not 1 <= len(refs) <= 5 or len(set(refs)) != len(refs):
        return []
    values = [t for t in local if t["id"] in refs]
    if len(values) != len(refs) or len({t.get("part") for t in values}) != 1:
        return []
    if any(not t["text"] or len(t["text"]) > 1000 for t in values):
        return []
    return [t for t in values if not is_question(t)]


def allowed_deletion(source, claim):
    """Only remove an exact duplicate reference to the same party in situ.

    Do not drop "parent", "subsidiary", "its" or a participant qualification.
    """
    if source == claim:
        return True
    if not source.startswith("公司") or not claim.startswith("公司"):
        return False
    if ROLE_SPLIT.search(source) or source.count("公司") != 2:
        return False
    i = source.find("公司", 2)
    return (
        i >= 6
        and len(source[i + 2 :]) >= 3
        and source[i - 1] not in "本其该由为替向从和与对给"
        and source[i + 2] != "的"
        and source[:i] + source[i + 2 :] == claim
    )


def independent_status(text, items):
    """An explicit *current* negative is not conditioned by a future disclosure."""
    claim = plain(text)
    if (
        not 8 <= len(claim) <= 100
        or not PENDING.search(claim)
        or not DENIED.search(claim)
        or AMBIGUOUS.search(claim)
        or CONTINUES.search(claim)
        or COMMA.search(claim)
        or not claim.startswith(("本公司", "公司", "目前", "我们", "我司", "当前", "现阶段"))
    ):
        return None
    for item in items:
        if is_question(item):
            continue
        raw = item["text"]
        if not 4 <= len(raw) <= 1000 or re.search(
            "撤回|更正|纠正|不属实|并非|作废|实为", plain(raw)
        ):
            continue
        for piece in SEGMENT.finditer(raw):
            if piece.start() and re.search(
                "例如|举例|假设|条件|仅供|不代表|澄清|此前|如果|除非|传闻|造谣|误传|据说|[引转]述",
                plain(raw[: piece.start()]),
            ):
                continue
            val = piece[0]
            if val.rstrip().endswith(("?", "？")):
                continue
            first, sep, rest = val.partition("，") if "，" in val else val.partition(",")
            if not sep or not FUTURE.search(plain(rest)):
                continue
            src = plain(first)
            if AMBIGUOUS.search(src) or not allowed_deletion(src, claim):
                continue
            if SUSPEND.search(plain(rest)) or re.search(
                "才|否则|如果不是|例外|取消|除非|除外|以上仅|成立条件|更正", plain(rest)
            ):
                continue
            return Support(item["id"], piece.start(), piece.start() + len(first))
    return None


def exact(text, items):
    """Support a full sentence or a series of complete adjacent sentences.

    Never discard a condition before a comma, a quotation marker, a number,
    or an internal punctuation mark. A leading greeting is non-substantive.
    """
    line = text.strip().rstrip("。!")
    if len(line) < 6 or re.search("[?？]", text):
        return None
    for t in items:
        if is_question(t):
            continue
        raw = t["text"]
        if len(raw) > 1000 or re.search(
            r"更正|修正为|不准确|作废|传闻|谣言|撤回|断章取义|并非事实|尚待核实|仅作示例|仅供讨论|未证实|不代表实际|没有依据",
            plain(raw),
        ):
            continue
        at = raw.find(line)
        if at < 0 or raw.find(line, at + 1) >= 0:
            continue
        end = at + len(line)
        prefix = raw[:at].rstrip()
        last = re.split("[。！？!?\n]", prefix)[-1]
        suffix = raw[end:].lstrip()
        continuation = suffix.lstrip("。！？!? \n")
        if last and not GREETING.fullmatch(plain(last).strip(" ,")):
            continue
        if suffix and suffix[0] not in "。！!":
            continue
        if SUSPEND.search(plain(continuation)[:18]) or re.search(
            "^[,，。 ]*(?:前提|例外|仅指|若|如果|如需|限于|另有|还要|除非|除外|只适用|需待|只有|以上)",
            plain(continuation),
        ):
            continue
        if prefix and re.search(
            r"如果|除非|假设|例如|若(?!干)|举例|所谓|据称|发布前|原本|以下为|有人说|对方说|传言|并未|谣言|更正|仅供|曾经|当时|过去|去年|先前|未确认|并非|不保证",
            plain(prefix[-98:]),
        ):
            continue
        return Support(t["id"], at, end)
    return None


def independent_item(text, cited):
    """Extremely narrow path for a sibling of a failed quantitative statement."""
    line = plain(text)
    if (
        len(cited) != 1
        or len(line) < 9
        or CONTINUES.search(line)
        or re.search(
            r"上述|上文|另一个|前者|后者|相关问题|同前|该项目|前述|该事项|如前|这(?:一|项|些|个|种|样|里|就是|部分|次)|他[们的]|其余|其(?:实际|相关|中)|后续再定|[?？]|^(?:其|这|此|由此|他|她|而|已|预计|目前还|同时|因此|所以|即|后续|此外|补充|再者|同样)|该笔|[（(]t[0-9]",
            line,
        )
    ):
        return None
    if not (
        re.search(
            r"公司|机构|团队|部门|业务|管理层|集团|生产线|工厂|中心|产品|平台|工业|项目组|订单|客户|发言人|委员会|股份|(?:组|部|方)负责",
            line,
        )
        or re.match(
            r"^[一-鿿a-z0-9]{2,12}(?:明确|已经|开始|目前|推出|预计|取得|确定|提供|实施|完成|实现|于|正在)",
            line,
        )
    ):
        return None
    return exact(text, cited)


def preserved_relation(text, items, proof):
    """Was the supposed transition already stated verbatim, on the same subject?

    Tie both selected evidence spans to a *single intact assertion*, and
    prohibit any change inside the relation. All remaining assertions have
    to match in order, apart from an optional non-assertive discourse prefix.
    """
    if len(proof) != 2 or not all(p["cited"] for p in proof):
        return None
    refs = {p["ref"] for p in proof}
    if len(refs) != 1 or {p["kind"] for p in proof} != {"cause", "effect"}:
        return None
    row = next((v for v in items if v["id"] in refs), None)
    if not row:
        return None
    first, last = sorted(proof, key=lambda v: v["start"])
    if first["end"] > last["start"] or min(e["end"] - e["start"] for e in proof) < 5:
        return None
    original = plain(row["text"][first["start"] : last["end"]])
    if not original or original not in plain(text):
        return None
    source = plain(row["text"])
    if re.search(
        "假设|前提|不代表|或许|例如|尚未|有望|可能|预计|拟定|如果|计划|并非|预期|是否|建议|可以考虑|传闻|\\?",
        source,
    ):
        return None
    parts = [k.strip() for k in re.split(r"(?<!\d),|,(?!\d)|[。;!]", plain(text)) if k.strip()]
    if not (1 <= len(parts) <= 6):
        return None
    for part in parts:
        if len(part) < 5:
            return None
        # A leading company may be elided when already named explicitly.
        ok = False
        for t in items:
            all_parts = re.split(r"(?<!\d),|,(?!\d)|[。;!]", plain(t["text"]))
            for candidate in all_parts:
                if candidate == part or candidate == "公司" + part:
                    ok = True
                if (
                    part.startswith("公司")
                    and candidate == "会" + part[2:]
                    and "公司" in plain(t["text"])
                ):
                    ok = True
        if not ok:
            return None
    return Support(row["id"], first["start"], last["end"])


def quoted_list(text, items, proof):
    """Distinguish a quoted list of names from a relationship introduced in the claim.

    Every operator under suspicion must be nested inside the original
    enumerated terms. In particular, co-presence across replies never
    licenses a bridge. Only a full quotation of two consecutive terms can
    make this test applicable.
    """
    from meeting_agent.studio.evidence_paths import LINK

    if not 1 <= len(items) <= 4 or not any(not p["cited"] for p in proof):
        return None
    if not all(t.get("speaker") == "答复方" for t in items):
        return None
    line = plain(text)
    words = list(LINK.finditer(line))
    if (
        not words
        or "、" not in line
        or re.search(
            "旨在|意图|意在|造成|因此|促进|借此|通过|用以|有利|以便|进一步|并使|实现|带动|增强|预期|要求|同意|目的|凭借",
            line,
        )
    ):
        return None
    for t in items:
        if not any(t["id"] == p["ref"] and p["cited"] for p in proof):
            continue
        original = t["text"]
        for match in re.finditer(r"[“「『]([^”」』]{5,80})[”」』]", original):
            names = re.split("[、，,]", plain(match[1]))
            if len(names) < 2 or any(not re.fullmatch(r"[一-鿿a-z0-9]{2,12}", x) for x in names):
                continue
            for a, b in zip(names, names[1:], strict=False):
                sequence = a + "、" + b
                start = line.find(sequence)
                if start < 0 or line.count(sequence) != 1:
                    continue
                end = start + len(sequence)
                if not all(start <= w.start() and w.end() <= end for w in words):
                    continue
                if (end < len(line) and line[end] not in "等、,。;”」』") or (
                    start and line[start - 1] not in "、,。;“「『"
                ):
                    continue
                if not re.search(
                    "战略|方针|策略|目标|指南|指引|理念|方向|规划|主题|重点", plain(original)
                ):
                    continue
                if re.search(
                    "取消|否认|改为|停止|不可|不能|放弃|若|不再|除非|假如|推迟|尚未|不考虑|仅供|尚需",
                    plain(original),
                ):
                    continue
                # Every other standalone assertion has to occur literally.
                clauses = plain(text).replace("与", "和").split(",")
                if not all(
                    sequence in s
                    or any(s in plain(row["text"]).replace("与", "和") for row in items)
                    for s in clauses
                ):
                    continue
                new = next(s for s in clauses if sequence in s)
                if re.search(
                    r"\d|更正|只有|不|生效|已经|实行|实现|要求|唯一|负责|带来|促使|导致|是为了", new
                ):
                    continue
                if "将" in new and not re.search("将|未来|计划", plain(original)):
                    continue
                if any(
                    len(x) >= 3 and x not in plain(original)
                    for x in re.findall(
                        r"[一-鿿]{3,}",
                        re.sub(
                            r"未来|继续|聚焦|侧重|重点|主要|方向|发展|思路|业务|规划|战略|措施|公司|作为|方面|坚持|围绕|将|以|等|会",
                            " ",
                            new.replace(sequence, " "),
                        ),
                    )
                ):
                    continue
                return Support(t["id"], match.start(1), match.end(1))
    return None


def corroborate(finding, items, text):
    if not finding or finding[0] != "exchange_join" or finding[1]["route"]["action"] != "withhold":
        return None
    proof = finding[1].get("review_evidence") or []
    if not proof or len(items) < 1 or len(items) > 5 or any(is_question(t) for t in items):
        return None
    anchor = preserved_relation(text, items, proof) or quoted_list(text, items, proof)
    if anchor:
        return anchor
    return None
