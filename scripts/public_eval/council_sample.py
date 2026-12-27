"""Read each column independently and retain intact internal sentences only."""

import json
import re
from collections import Counter
from importlib.metadata import version

from scripts.public_eval.blind_sample import HAN, RISK, SKIP, key, norm
from scripts.public_eval.blind_sources import PUBLIC, WORK, load, sha
from scripts.public_eval.council_archive import CANDIDATES, MANIFEST, ROOT

LEDGER = PUBLIC / "council-sample.json"
ROSTER = WORK / "council-raw.json"
SENTENCE = re.compile(r"(?<=[。！？])([^。！？；：]{47,135}。)")
PROCEDURE = re.compile(
    r"先生|女士|阁下|主席|表决|通过议程|议事规则|发言[者人]|开会|散会|请.{0,15}发言|书面发言|安全理事会现在|我感谢|我欢迎|谢谢|会议记录|更正|投[票了]|方括号|\[|\]|…|�|/|\*|引号"
)


def parts(column):
    # Exclude the initial text even if it appears to begin a sentence. It
    # might continue a different column or page. Never join two columns.
    text = re.sub(r"\s+", "", column)
    for m in SENTENCE.finditer(text):
        value = m[0]
        if "，" not in value or len(HAN.findall(value)) < 40:
            continue
        if SKIP.search(value) or PROCEDURE.search(value):
            continue
        if any(c in value for c in "（）“”‘’「」【】()<>?!"):
            continue
        yield value


def candidates(code, stamp):
    import pypdfium2

    raw = (ROOT / (code + ".pdf")).read_bytes()
    if sha(raw) != stamp:
        raise ValueError("unexpected version")
    with pypdfium2.PdfDocument(raw) as doc:
        if len(doc) < 2 or len(doc) > 160:
            return
        for index in range(1, min(len(doc), 21)):
            page = doc[index]
            try:
                width, height = page.get_size()
                if abs(width - 612) > 1 or abs(height - 792) > 1 or page.get_rotation():
                    continue
                text = page.get_textpage()
                try:
                    header = text.get_text_bounded(errors="replace")[:140]
                    year = re.search(r"\d{1,2}/\d{1,2}/20(2[45])\b", header)
                    if not year or "S/PV." + code not in header:
                        continue
                    for side, (left, right) in enumerate(((36, 303), (309, 576))):
                        body = text.get_text_bounded(
                            left=left, right=right, top=714, bottom=85, errors="replace"
                        )
                        for item in parts(body):
                            yield [index + 1, side], item, "year" + year[1]
                finally:
                    text.close()
            finally:
                page.close()


def grams(text):
    return {text[i : i + 10] for i in range(len(text) - 9)}


def freeze():
    if version("pypdfium2") != "5.15.2":
        raise ValueError("reader must be pypdfium2==5.15.2")
    info = load(MANIFEST)
    if sha(CANDIDATES.read_bytes()) != info["input"]:
        raise ValueError("selection changed")
    prev = [
        norm(v[-1])
        for k in ("pilot", "transfer", "sealed", "business", "rewrite")
        for v in load(WORK / (k + ".json"))
    ]
    previous = "\n".join(prev)
    seen = [grams(x) for x in prev]
    docs = set()
    counts = Counter()
    evidence = []
    rows = []
    for code, stamp in sorted(info["files"].items(), key=lambda v: key("council-3-" + v[0])):
        counts["files"] += 1
        if stamp in docs:
            counts["duplicate"] += 1
            continue
        docs.add(stamp)
        if len(rows) >= 64:
            counts["reserve"] += 1
            continue
        priority = len(rows) % 2 == 0
        pool = sorted(
            candidates(code, stamp),
            key=lambda v: (bool(RISK.search(v[1])) != priority, key(stamp + v[1])),
        )
        for place, txt, domain in pool:
            current = norm(txt)
            g = grams(current)
            if current[:24] in previous or any(
                len(g & p) >= 0.45 * min(len(g), len(p)) for p in seen if p
            ):
                continue
            # Alternate generators separately within both sampling strata.
            model = "small" if len(rows) % 4 in (0, 3) else "large"
            sample = key(f"{stamp}:{place}:{txt}")
            rows.append([sample, domain, model, stamp, place, txt])
            evidence.append(len(current))
            counts[model] += 1
            counts[domain] += 1
            counts["included"] += 1
            counts["cue"] += int(bool(RISK.search(txt)))
            previous += "\n" + current
            seen.append(g)
            break
        else:
            counts["no_eligible_sentence"] += 1
        if counts["files"] % 10 == 0:
            print("checked", counts["files"], flush=True)
    raw = json.dumps(sorted(rows), ensure_ascii=False, separators=(",", ":"))
    if ROSTER.exists() and ROSTER.read_text() != raw:
        raise ValueError("different sample")
    data = {
        "input": key(raw),
        "counts": dict(counts),
        "n": len(rows),
        "min_length": min(evidence),
        "max_length": max(evidence),
    }
    if LEDGER.exists() and load(LEDGER) != data:
        raise ValueError("cannot replace frozen record")
    LEDGER.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    ROSTER.write_text(raw)
    print(data)


if __name__ == "__main__":
    freeze()
