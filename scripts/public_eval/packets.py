"""Prepare a local, review-required set of real query excerpts, never submit it.

Cases selected from short, non-personal, public training queries before
comparing ranking arms. Deliberately no answers, labels, meeting titles,
timestamps, account identifiers or speaker names in the outbound packet.
"""

import argparse
import json
import re

from scripts.public_eval.collect import HOME, sha
from scripts.public_eval.score import build, minutes
from scripts.public_eval.sources import records

# The six hexadecimal digits are prefixes of public source hashes.
PAIRS = {
    "academic": [
        ("f9f5f2", 3),
        ("0ac1ad", 0),
        ("0063ff", 0),
        ("368d81", 3),
        ("7274bb", 2),
        ("368d81", 1),
        ("324e7e", 2),
        ("2cdccd", 4),
    ],
    "mot": [
        ("872345", 0),
        ("872345", 1),
        ("c99920", 0),
        ("c99920", 7),
        ("c99920", 4),
        ("a87a1f", 2),
        ("a87a1f", 5),
        ("c99920", 2),
    ],
}
RUNS = HOME / "runs/mimo"


def cases():
    for domain, ids in PAIRS.items():
        store = list(records(domain, "train"))
        for prefix, sequence in ids:
            (r,) = [r for r in store if r.uid.startswith(prefix)]
            yield r, r.queries[sequence]


def scrub(text):
    text = re.sub(r"\{[^}]*\}", " ", text)
    text = re.sub(
        r"(?i)\bhttps?://\S+|\b[\w.+-]+@[\w.-]+\.\w+|(?:\+?\d[- ]*){8,}", "[masked]", text
    )
    text = re.sub(
        r"\b(?:Professor|Grad|PhD|Postdoc|Undergrad|Student)\s+[A-Z]\b", "[speaker]", text
    )
    text = re.sub(
        r"\b[A-Z][a-z]{2,}\b",
        lambda m: (
            m.group().lower()
            if m.group().lower()
            in {
                "and",
                "but",
                "this",
                "that",
                "was",
                "for",
                "the",
                "well",
                "what",
                "how",
                "summarize",
                "could",
                "when",
                "who",
                "there",
                "you",
                "then",
                "actually",
                "let",
                "right",
                "because",
                "yeah",
                "here",
                "now",
                "not",
                "okay",
                "will",
                "why",
                "like",
                "all",
                "maybe",
                "did",
                "something",
                "just",
                "those",
                "yes",
                "have",
                "they",
                "probably",
                "does",
                "which",
                "can",
                "one",
                "some",
            }
            else "[name]"
        ),
        text,
    )
    text = re.sub(
        r"[\u3400-\u9fff]{2,5}(?:部长|司长|局长|副主任|记者提问|副主席|总书记|主席|教授|先生|女士|代表发言)",
        "发言人",
        text,
    )
    text = re.sub(
        r"(?:中华人民共和国|交通运输部|上海海事局|民航局|中国民航|中国交通|国务院|国家邮政局)",
        "有关部门",
        text,
    )
    return remove_identifiers(text)


def remove_identifiers(text):
    # Conservative first pass only. Inspect each remaining phrase before use.
    text = re.sub(
        r"[^。，,！？；]*(?:书记|发言人|规划师|司长|主任|记者|局长|教授|主席|部长|先生|女士|总理|嘉宾)[^。，,！？；]*",
        "[略]",
        text,
    )
    text = re.sub(
        r"(?:长三角|环渤海|粤港澳大湾区|北京|上海|江苏|沪、苏、皖|成渝|川渝|重庆|四川|湖北|鄂州花湖)",
        "[区域]",
        text,
    )
    text = re.sub(
        r"(?:新华社|央视|有关部门|党中央|国家铁路局|海事局|邮政局|中国民航|民航局)", "[机构]", text
    )
    text = re.sub(r"SpeechDat|[A-Z][a-z]+[A-Z][A-Za-z]*", "[dataset]", text)
    text = re.sub(r"\\{[^}]*$", "", text)
    return " ".join(text.split()).lower()


def pack(arm):
    outbound = []
    labels = []
    for i, (record, q) in enumerate(cases()):
        doc, projection = build(record)
        answer = minutes.answer(doc, q.question, minutes.local_minutes(doc))
        ids = list(dict.fromkeys(ref for item in answer["items"] for ref in item["refs"]))[:3]
        material = []
        sources = []
        for ref in ids:
            t = doc["turns"][int(ref[1:]) - 1]
            assert t["id"] == ref
            chunk = (
                minutes.excerpt_for_question(t, q.question, 200)
                if hasattr(minutes, "excerpt_for_question")
                else t["text"][:200]
            )
            value = scrub(chunk)
            if value:
                material.append(value)
                sources.append(projection[ref])
        case = f"{arm}{i:02d}"
        if material:
            outbound.append({"case": case, "question": scrub(q.question), "passages": material})
        labels.append(
            {"case": case, "uid": record.uid, "source_positions": sources, "spans": q.spans}
        )
    return outbound, labels


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("arm", choices=["old", "new", "third"])
    args = p.parse_args()
    packets, truth = pack(args.arm)
    RUNS.mkdir(mode=0o700, parents=True, exist_ok=True)
    for label, data in ((args.arm, packets), (args.arm + "-truth", truth)):
        f = RUNS / (label + ".json")
        with f.open("x", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
            fp.write("\n")
        print(label, len(data), sha(f))
    print("Local preparation only. Manually inspect every excerpt before approving its hash.")
