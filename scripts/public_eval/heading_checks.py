"""Offline checks for source-line coverage, metadata fields, redaction and import hints."""

import argparse
import json
from collections import Counter

from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.heading_archive import DEST, REV

OUT = PUBLIC / "heading-attribution.json"
STAGES = ("initial", "trial", "current")
SPLITS = ("dev", "review")


def load():
    def read(name):
        return json.loads((DEST / (name + ".json")).read_text(encoding="utf-8"))

    return {
        "assignment": {k: {v: read("assign-" + v + "-" + k) for v in STAGES} for k in SPLITS},
        "preflight": read("heading-source-preview"),
        "hints": read("heading-hints"),
    }


def require(cond, reason):
    if not cond:
        raise ValueError(reason)


def verify(data):
    source = json.loads((PUBLIC / "heading-mask.json").read_text(encoding="utf-8"))
    total = Counter()
    for key in SPLITS:
        values = data["assignment"][key]
        preflight = data["preflight"][key]
        signature = source["cases"][key]["initial"]["inputs"]
        require(
            all(v["source"] == REV and v["inputs"] == signature for v in values.values()),
            "source order",
        )
        a, b, c = [values[n]["stats"] for n in STAGES]
        for v in [a, b, c]:
            require(
                all(
                    v.get(k) == c.get(k)
                    for k in ("files", "speech", "label", "later", "note", "section", "unbound")
                ),
                "alignment",
            )
            require(v["all_content"] == c["files"], "lost characters")
        require(a["bound"] == 0 and c["incorrect_label"] == 0, "attribution")
        require(c["bound"] + c.get("resolution_body", 0) == c["speech"], "reference scope")
        require(b["bound"] + (25 if key == "review" else 0) == c["bound"], "indented lists")
        require(
            c["later_bound"] == c["later"] and not c.get("unexpected_assignment", 0),
            "continued speech",
        )
        require(c["body_same"] == c["speech"] + c.get("unbound", 0), "words changed")
        require(
            c["label_as_voice"] == c["section_as_voice"] == c["note_as_voice"] == 0,
            "aside as speech",
        )
        require(preflight["shown"] == c["segments"] == c["body_windows"], "preflight selection")
        require(preflight["context"] == c["section"] + c["label"] + c["note"], "source context")
        require(
            preflight["files"] == c["files"]
            and preflight["labels"] == source["cases"][key]["initial"]["stats"]["long_names"],
            "privacy population",
        )
        require(
            all(preflight[k + "_visible"] == 0 for k in ("preview", "markdown", "json", "text")),
            "heading visible",
        )
        total.update(c)
    for key, n in {
        "all_content": 442,
        "label": 95062,
        "note": 1796,
        "speech": 104168,
        "bound": 104164,
        "later": 9113,
        "unbound": 34,
        "resolution_retained": 4,
    }.items():
        require(total[key] == n, "unexpected pooled " + key)
    h = data["hints"]
    for k, n in {
        "technical": 649,
        "scs": 870,
        "node_tsc": 369,
        "wasm_notes": 472,
        "dev": 165,
        "review": 277,
    }.items():
        require(h[k] == n and h[k + "_hint"] == (n if k in SPLITS else 0), "hint activation")
    print(
        "Checked 442 files, 104,164 attributed lines, four printed resolutions and 2,360 other document controls."
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = load() if args.write else json.loads(OUT.read_text(encoding="utf-8"))
    verify(data)
    if args.write:
        OUT.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
