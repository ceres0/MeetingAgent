"""Check frozen counts only. This report never queries GitHub or reads a transcript in CI."""

import argparse
import json

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.heading_archive import DEST, REV

DESTINATION = PUBLIC / "heading-mask.json"
OUTPUTS = ("preview", "json", "text", "markdown")
STAGES = ("initial", "literal", "final")


def gather():
    def get(name):
        return json.loads((DEST / (name + ".json")).read_text(encoding="utf-8"))

    return {
        "corpus": REV,
        "preflight": {v: get("preflight-" + v) for v in ("initial", "final")},
        "cases": {s: {v: get(f"mask-{v}-{s}") for v in STAGES} for s in ("dev", "review")},
    }


def require(test, message):
    if not test:
        raise ValueError(message)


def verify(data):
    require(data["corpus"] == REV, "source")
    for tag, preflight in data["preflight"].items():
        require(
            preflight.get("too_long", 0) == 0 and preflight["files"] == 442,
            "actual preview file count",
        )
        for label, n in (("marked", 95062), ("unmarked", 3)):
            require(preflight[label] == n, "title coverage")
            require(preflight[label + "_visible"] == (n if tag == "initial" else 0), "title match")
    for name, series in data["cases"].items():
        require(len({v["inputs"] for v in series.values()}) == 1, "unaligned input")
        dev = name == "dev"
        prior, trial, final = (series[s]["stats"] for s in STAGES)
        for stage, record in series.items():
            item = record["stats"]
            require(record["source"] == REV, "manifest identity")
            require(
                record["selection"]
                == {"candidates": 455, "other": 3, "weak": 10, "dev": 165, "review": 277},
                "selection",
            )
            require(
                item["files"] == (165 if dev else 277)
                and item["headers"] == (52298 if dev else 42764),
                "names and files",
            )
            require(item["long_names"] == (3732 if dev else 4265), "normalized labels")
            require(item["short_headers"] == (5 if dev else 278), "short label count")
            require(item["body_lines"] == prior["body_lines"], "changed legacy content")
            require(
                item["header_labels_visible"] == (item["headers"] if stage == "initial" else 0),
                "protected markers",
            )
            for fmt in OUTPUTS:
                require(0 <= item[fmt + "_visible"] <= item["long_names"], "invalid count")
                if stage != "initial":
                    require(item[fmt + "_visible"] == item[fmt + "_files"] == 0, "residual heading")
        require(prior["markdown_visible"] == (286 if dev else 319), "Markdown reference")
        require(
            prior["body_edited"] < final["body_edited"] <= trial["body_edited"],
            "unexpected text coverage",
        )
    print(
        "Verified 442 public transcript preflights, 95,062 explicit labels, 3 loose headings and three masked formats."
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    data = gather() if args.write else json.loads(DESTINATION.read_text(encoding="utf-8"))
    verify(data)
    if args.write:
        DESTINATION.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
