"""Join only aggregate PDF readings after verifying file and question pairing."""

import argparse
import re

from scripts.public_eval.field_archive import OUT
from scripts.public_eval.summarize import load, write

GROUPS = ("ir-dev", "ir-test", "fed-dev", "fed-test")


def report(run):
    folder = OUT / run
    summary = {}
    for group in GROUPS:
        file = load(folder / f"{group}.json")
        qa = load(folder / f"questions-{group}.json")
        if (
            not file["code"] == summary.setdefault("code", file["code"]) == qa["code"]
            or file["files"] != qa["files"]
        ):
            raise ValueError("unpaired product")
        block = summary[group] = {"import": file, "questions": qa}
        if group.startswith("fed-"):
            omitted = load(folder / f"omitted-{group.split('-')[1]}.json")
            if omitted["code"] != summary["code"]:
                raise ValueError("missing-answer version changed")
            block["removed"] = omitted
    return summary


def compare(run):
    """Retain early failures even when the evaluator itself had to change."""
    final = report(run)
    stages = []
    for name in (
        "pdf_first",
        "pdfHeld",
        "pdfOldControl",
        "pdfTuned",
        "pdfQuestion2",
        "pdfRole",
        "pdfBoundary",
    ):
        records = {}
        for group in GROUPS:
            for title, key in [
                (group, "import"),
                ("questions-" + group, "questions"),
                ("omitted-" + group.split("-")[1], "removed"),
            ]:
                f = OUT / name / f"{title}.json"
                if not f.exists() or key not in final[group]:
                    continue
                data = load(f)
                if data["signature"] != final[group][key]["signature"]:
                    raise ValueError("inputs changed")
                records.setdefault(group, {})[key] = data
        if records:
            stages.append({"stage": name, "results": records})
    return stages


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument(
        "--history", action="store_true", help="Local intermediary logs are optional"
    )
    opts = parser.parse_args()
    if not re.fullmatch(r"[\w-]{1,50}", opts.run):
        parser.error("unsafe run")
    root = OUT / opts.run
    write(root / "pdf.json", report(opts.run))
    if opts.history:
        write(root / "pdf-trials.json", compare(opts.run))
