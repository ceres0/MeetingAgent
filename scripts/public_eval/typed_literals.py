"""Real published questions. Score disclosure of visible dates and quantities separately from QA rank."""

import argparse
import json
import re
import unicodedata
from collections import Counter
from datetime import date

from meeting_agent.studio.constraints import check_excerpt_numbers
from scripts.public_eval.field_archive import OUT
from scripts.public_eval.field_dialogue import SOURCES, role_record
from scripts.public_eval.field_qa import corpus
from scripts.public_eval.score import build, minutes
from scripts.public_eval.sources import digest

DEST = OUT / "typed-reading"
UNITS = "万人次 万人民币 万人 万户 万亩 万吨 亿元 万亿元 人民币 万元 美元 万美元 港元 欧元 家 户 人次 人 名 份 例 项 个百分点 百分点 个月 公顷 平方米 公里 天 小时 分钟 次 元 吨".split()
TOKEN = re.compile(
    r"(?<![\dA-Za-z_.#])(?:(?:(?P<y>(?:19|20)\d\d)\s*年\s*)?(?P<m>\d{1,2})\s*月\s*(?P<d>\d{1,2})\s*[日号]"
    r"|(?P<money>[+-]?[0-9]{1,8}(?:[ ,][0-9]{3})*(?:[.][0-9]{1,5})?)\s*(?P<unit>"
    + "|".join(sorted(UNITS, key=len, reverse=True))
    + r"))"
)


def fold(s):
    return "".join(unicodedata.normalize("NFKC", s).split()).replace("−", "-").replace(",", "")


def probes(text):
    q = unicodedata.normalize("NFKC", text)
    for match in TOKEN.finditer(q):
        left = q[: match.start()].rstrip()
        if left.endswith(("第", "编号", "版本")) or re.search(r"\d,$", left):
            continue
        if match["m"]:
            try:
                date(int(match["y"] or 2000), int(match["m"]), int(match["d"]))
            except ValueError:
                continue
            kind = "calendar"
        else:
            if match["unit"] in ("名", "人", "项", "次", "户", "家", "例") and q[
                match.end() :
            ].startswith(("单", "物", "目", "中", "里", "口", "才", "均", "年")):
                continue
            kind = "amount"
        yield kind, fold(match[0])


def present(value, passages):
    # Check a month/day inside a fully dated citation. 日 and 号 are both day labels.
    # If a year was explicitly requested, it must be present and equal.
    target = TOKEN.fullmatch(value)
    for passage in passages:
        text = unicodedata.normalize("NFKC", passage)
        for m in TOKEN.finditer(text):
            if fold(m[0]) == value:
                return True
            if target and target["m"] and m["m"] and (not target["y"] or target["y"] == m["y"]):
                if int(target["m"]) == int(m["m"]) and int(target["d"]) == int(m["d"]):
                    return True
    return False


def warnings(response):
    return {fold(term) for term in response.get("unseen_numbers", [])}


def assess(sources, trace=False):
    stats = Counter()
    signature = []
    for source in sources:
        for r in corpus(source)[0]:
            stats["files"] += 1
            stats["all_questions"] += len(r.queries)
            topics = [list(dict.fromkeys(probes(q.question))) for q in r.queries]
            if not any(topics):
                continue
            stats["eligible_files"] += 1
            record, _ = role_record(r)
            doc, mapping = build(record)
            notes = minutes.local_minutes(doc)
            for pos, q in enumerate(record.queries):
                values = topics[pos]
                if not values:
                    continue
                question = q.question
                signature.append([record.uid, pos, digest(question), q.spans, values])
                stats["eligible"] += 1
                result = minutes.answer(doc, question, notes)
                strict = minutes.answer(doc, question, notes, strict=True)

                def first_hit(response, mapping=mapping, q=q):
                    if not response["items"]:
                        return False
                    match = mapping[response["items"][0]["refs"][0]]
                    return any(a <= match <= b for a, b in q.spans)

                stats["default_first"] += int(first_hit(result))
                stats["strict_first"] += int(first_hit(strict))
                stats["strict_context"] += int(bool(strict.get("background_unverified")))
                stats["strict_wrong"] += int(bool(strict["items"]) and not first_hit(strict))
                stats["strict_empty"] += int(not strict["items"])
                stats["default_empty"] += int(not result["items"])
                stats["partial_or_warned"] += int(bool(result.get("unseen_numbers")))
                passages = [t["text"] for t in result["items"]]
                detected = warnings(result)
                for kind, value in values:
                    stats[kind + "_question_terms"] += 1
                    if passages:
                        state = "present" if present(value, passages) else "absent"
                        stats[kind + "_" + state] += 1
                        stats[kind + "_" + state + "_warned"] += int(value in detected)
                        if (
                            state == "absent"
                            and value not in detected
                            and any(t in value for t in detected)
                        ):
                            stats["partial_term_only"] += 1
                    # One control per token, in isolation to avoid competing
                    # terms and the production cap of 12 warnings per question.
                    challenge = "是否为" + value + "？"
                    keep = {"items": [{"text": "记录显示" + value + "。"}]}
                    without = {"items": [{"text": "记录显示数量尚待核对。"}]}
                    wrong = re.sub(r"\d", lambda m: str((int(m[0]) + 1) % 10), value, count=1)
                    change = {"items": [{"text": "记录显示" + wrong + "。"}]}
                    for label, shown in (("same", keep), ("missing", without), ("changed", change)):
                        check = check_excerpt_numbers(challenge, shown)
                        stats["control_" + label] += 1
                        stats["control_" + label + "_warned"] += int(value in warnings(check))
        if trace:
            print(source, stats["files"], stats["eligible"], flush=True)
    return {"signature": digest(json.dumps(signature, ensure_ascii=False)), "stats": dict(stats)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("label", choices=["initial", "wide", "current"])
    parser.add_argument("--split", choices=("dev", "replay", "all"), default="all")
    args = parser.parse_args()
    DEST.mkdir(parents=True, exist_ok=True)
    for name in ["dev", "replay"]:
        if args.split not in (name, "all"):
            continue
        summary = assess([s for s in SOURCES if (name == "dev") == s.endswith("-dev")], True)
        path = DEST / f"{args.label}-{name}.json"
        encoded = json.dumps(summary, indent=2, sort_keys=True) + "\n"
        if args.label == "initial" and path.exists() and encoded != path.read_text():
            raise SystemExit("keep the original baseline intact")
        path.write_text(encoded)
        print(name, summary, flush=True)


if __name__ == "__main__":
    main()
