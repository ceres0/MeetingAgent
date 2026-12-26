"""Keep filing, ownership and unassigned review outcomes separate."""

import argparse
import re

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.summarize import load, write


def compare(old, new):
    report = {"sources": {}, "whole": load(OUT / new / "html.json")}
    for version, run in (("before", old), ("after", new)):
        transfer = load(OUT / run / "transfer.json")
        report[version] = transfer["code"]
        report.setdefault("transfer", {})[version] = transfer["sets"]
        for group in ["i18n", "apa"]:
            for split in ["dev", "test", "later"]:
                name = group + "-" + split
                r = load(OUT / run / f"{name}.json")
                s = report["sources"].setdefault(name, {"signature": r["signature"]})
                if r["code"] != report[version] or r["signature"] != s["signature"]:
                    raise ValueError("different inputs")
                s[version] = r["modes"]
    for group, records in report["transfer"]["before"].items():
        other = report["transfer"]["after"][group]
        if records["selection"] != other["selection"]:
            raise ValueError("transfer input drift")
    if report["whole"]["code"] != report["after"]:
        raise ValueError("HTML drift")
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True)
    p.add_argument("--candidate", required=True)
    args = p.parse_args()
    if not all(re.fullmatch(r"[\w-]{1,50}", a) for a in vars(args).values()):
        p.error("invalid run name")
    write(OUT / args.candidate / "receipts.json", compare(args.baseline, args.candidate))
