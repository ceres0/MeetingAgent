"""After input freeze, audit forum indicators separately from generic multi-turn interviews."""

import argparse
import html
import re

from scripts.public_eval import balance_gate as gate
from scripts.public_eval import balance_inputs as material
from scripts.public_eval import balance_ledger as ledger
from scripts.public_eval import balance_report as report
from scripts.public_eval.clause_report import request_metrics
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.semantic_runner import save

TAG = PUBLIC / "balance-formats.json"
OUT = PUBLIC / "balance-forums.json"
TITLE = re.compile(r"<title.*?>(.*?)</title>", re.I | re.S)
EVENT = re.compile("圆桌|论坛|高峰对话|交流会|峰会|大会|沙龙")
MEDIA = re.compile(r"报$|财经$|网商$|网$|传媒$|杂志$|周刊$|媒体$|日报$")


def tag():
    manifest = load(material.SAMPLE)
    require(
        sha(material.LOCAL.read_bytes()) == manifest["provenance"]
        and sha(material.DATA.read_bytes()) == manifest["material"],
        "material not original",
    )
    rows = []
    for i, (item, source) in enumerate(
        zip(load(material.DATA), load(material.LOCAL), strict=True), 1
    ):
        if item[1] != "panel":
            continue
        data = material.speakers.decode(material.pages.read(source["id"]))
        title = TITLE.search(data)
        visible = bool(title and EVENT.search(html.unescape(title[1])))
        paragraphs = material.speakers.paragraphs(data)
        names = {
            r[2]
            for r in material.speakers.turns(paragraphs)
            if r and item[3][0] - 1 <= r[0] < item[3][1]
        }
        require(len(names) == item[4][0], "speaker count changed")
        role = any(MEDIA.search(n) for n in names)
        repeated = any(len(re.findall("发言人[A-Z]", t)) >= 2 for _, t in item[-1])
        rows.append([i, visible, role, repeated])
    return dict(sample=sha(material.SAMPLE.read_bytes()), meta=rows)


def bands():
    registered = load(TAG)
    sample = load(material.SAMPLE)
    meta = registered["meta"]
    require(
        registered["sample"] == sha(material.SAMPLE.read_bytes())
        and [row[0] for row in meta]
        == [i for i, r in enumerate(sample["schedule"], 1) if r[0] == "panel"]
        and all(len(row) == 4 and all(type(x) is bool for x in row[1:]) for row in meta),
        "unpaired web indicator",
    )
    events = {i - 1 for i, c, _, _ in meta if c}
    more = {i - 1 for i, _, _, _ in meta if sample["schedule"][i - 1][2] >= 3}
    media = {i - 1 for i, _, m, _ in meta if m}
    labels = {i - 1 for i, _, _, x in meta if x}
    all_panels = {i - 1 for i, *_ in meta}
    return dict(
        title=events,
        named_group=events & more,
        others=all_panels - events,
        two=all_panels - more,
        three=more,
        organization=media,
        multiple_labels=labels,
        cautious=(events & more) - labels - media,
    )


def study():
    records, _, _, _ = ledger.load_results()
    data = {"manifest": sha(TAG.read_bytes()), "primary": sha(report.OUT.read_bytes()), "bands": {}}
    for key, selection in bands().items():
        used = [q for q in records if q["record"]["key"] in selection]
        require(2 * len(selection) == len(used), "cohort no longer paired")
        entries = [r for q in used for r in q["statements"]]
        data["bands"][key] = dict(
            groups=len(selection),
            clusters=len({q["record"]["cluster"] for q in used}),
            counts={name: stats(entries, name) for name in gate.METHODS},
            replies={name: request_metrics(used, name) for name in gate.METHODS},
        )
    return data


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--register", action="store_true")
    group.add_argument("--write", action="store_true")
    args = p.parse_args()
    if args.register:
        save(TAG, tag())
        print({k: len(v) for k, v in bands().items()})
    else:
        data = study()
        if args.write:
            save(OUT, data)
        require(load(OUT) == data, "different forum estimates")
        print({k: v["groups"] for k, v in data["bands"].items()})
