"""Select one intact excerpt per meeting without generator or verification outputs."""

import json
import re
import unicodedata
from collections import Counter, defaultdict

from scripts.public_eval.blind_sources import PUBLIC, WORK, docs, sha

BATCHES = {"pilot": 24, "transfer": 28, "sealed": 24}
RISK = re.compile(
    r"如果|假如|除非|待.{1,10}[后後]|(?:通[過过]|完成)[后後]|才能|只要|[建提][議议]|希望|[計计][划畫劃]|可能|也許|[预預]計|預定|[决決]定|[确確][认認]|同意|支持|反[對对]|不[能可會会是需打]|未[能完通定達]|[没沒]有|取消|尚未|應該|应该|[暂暫]時|[暂暫][缓緩]|[负負][责責]|交付|承[诺諾]|[签簽]署|[暂暫]停"
)
SKIP = re.compile(
    r"@|https?:|www\.|[<>]|#\d|(?:\d[ \-]?){7,}|[|{}]|逐字稿|出席[人名]|[会會][议議](?:日期|地[點点]|[时時][间間]|[链連]接|主持)|[联聯][络絡]方式|电话|電話|[郵邮][箱件]|身[分份][證证]|[^ ]\.com\b",
    re.I,
)
HAN = re.compile("[一-鿿]")
SPEECH = re.compile(r"^[\u3000 ]*[\u3400-\u9fff·‧]{2,15}[：:]\s*(.*)")
SPLIT = re.compile(r"[^。？！!?；;]+(?:[。？！!?；;]+|$)")


def key(text):
    return sha(text.encode())


def norm(text):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", text).casefold())


def windows(text):
    if 34 <= len(text) <= 136:
        yield text
    else:
        for item in SPLIT.finditer(text):
            line = item[0].strip()
            if 34 <= len(line) <= 136:
                yield line


def candidates(kind, body):
    code = False
    for i, raw in enumerate(body.splitlines(), 1):
        if raw.lstrip().startswith(chr(96) * 3):
            code = not code
            continue
        if code or not raw.strip() or raw.lstrip().startswith(("#", ">", "|", "![", "---")):
            continue
        if kind == "council":
            line = SPEECH.sub(r"\1", raw).strip()
            if (
                not line.endswith("。")
                or "，" not in line
                or re.match("^(?:[一-十]、|案由|[說说]明|決議|出席|時[間　]|[附表]件)", line)
            ):
                continue
        else:
            line = re.sub(r"^\s*(?:[-+*]|\d{1,2}[.)、])\s+", "", raw).strip()
        for sentence in windows(line):
            if (
                len(HAN.findall(sentence)) < 17
                or SKIP.search(sentence)
                or sentence.endswith(("?", "？", "：", ":", "…"))
                or sentence.count("「") != sentence.count("」")
                or sentence.count("（") != sentence.count("）")
            ):
                continue
            yield i, sentence


def previous():
    # Restrict to earlier public materials, never use the user's own store.
    from scripts.public_eval.claim_cases import unseen
    from scripts.public_eval.field_dialogue import SOURCES
    from scripts.public_eval.field_qa import corpus
    from scripts.public_eval.heading_archive import sources
    from scripts.public_eval.sources import records

    for _, _, body in sources(Counter()):
        yield body
    for _, _, body in unseen():
        yield body
    for source in SOURCES:
        for record in corpus(source)[0]:
            yield "\n".join(x[1] for x in record.turns)
    for split in ("train", "dev", "test"):
        for record in records("vcsum", split):
            yield "\n".join(x[1] for x in record.turns)


def freeze():
    old = "\n".join(map(norm, previous()))
    stats = defaultdict(Counter)
    families = defaultdict(list)
    documents = set()
    for kind, identifier, body in docs():
        counts = stats[kind]
        counts["files"] += 1
        doc_key = key(norm(body))
        if doc_key in documents:
            counts["duplicate"] += 1
            continue
        documents.add(doc_key)
        if kind == "council" and sum(bool(SPEECH.match(q)) for q in body.splitlines()) < 10:
            counts["not_dialogue"] += 1
            continue
        bucket = "council" if kind == "council" else "community"
        excerpts = list(candidates(kind, body))
        if not excerpts:
            counts["no_excerpt"] += 1
            continue
        families[bucket].append((key("sort3:" + identifier), kind, doc_key, excerpts))
    used = []
    packs = defaultdict(list)
    for family, items in sorted(families.items()):
        order = iter(sorted(items))
        for stage, limit in BATCHES.items():
            accepted = 0
            for _, kind, document_key, lines in order:
                counts = stats[kind]
                priority = accepted % 2 == 0
                options = sorted(
                    lines,
                    key=lambda x, priority=priority, document_key=document_key: (
                        bool(RISK.search(x[1])) != priority,
                        key(f"{document_key}:{x[0]}:{x[1]}"),
                    ),
                )
                for index, excerpt in options:
                    normalized = norm(excerpt)
                    if len(normalized) < 18 or normalized in old or normalized[:24] in old:
                        counts["prior_overlap_skips"] += 1
                        continue
                    grams = {normalized[i : i + 10] for i in range(len(normalized) - 9)}
                    if any(len(grams & g) >= 0.45 * min(len(grams), len(g)) for g in used):
                        counts["near_overlap_skips"] += 1
                        continue
                    used.append(grams)
                    risk = bool(RISK.search(excerpt))
                    sample = key(f"sample:{document_key}:{index}:{excerpt}")
                    packs[stage].append([sample, kind, document_key, index, risk, excerpt])
                    counts[stage] += 1
                    accepted += 1
                    break
                else:
                    counts["no_distinct_text"] += 1
                if accepted == limit:
                    break
            if accepted < limit:
                print("limited", family, stage, accepted)
        for _, kind, *_ in order:
            stats[kind]["reserve"] += 1
    result = {"sources": stats, "batches": {}}
    for stage, rows in packs.items():
        rows.sort()
        raw = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
        target = WORK / (stage + ".json")
        if target.exists() and target.read_text() != raw:
            raise ValueError("changed input order")
        target.write_text(raw)
        result["batches"][stage] = {
            "input": key(raw),
            "n": len(rows),
            "cues": sum(v[4] for v in rows),
            "domains": dict(Counter(v[1] for v in rows)),
        }
    return result


if __name__ == "__main__":
    summary = freeze()
    dest = PUBLIC / "blind-sample.json"
    if dest.exists() and json.loads(dest.read_text()) != summary:
        raise ValueError("different inventory")
    dest.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, ensure_ascii=False))
