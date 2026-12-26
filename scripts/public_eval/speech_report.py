"""Create paired speech tables locally, or verify the aggregate-only release offline."""

import argparse
import json
import re
from collections import Counter
from pathlib import Path

from meeting_agent.studio import speech_decode
from scripts.public_eval.field_archive import PUBLIC
from scripts.public_eval.speech_archive import SPLITS, assets
from scripts.public_eval.speech_data import ROOT, SOURCE, sha
from scripts.public_eval.speech_long import LONG, recordings
from scripts.public_eval.speech_metrics import summary

SCORES = ROOT / "scores"
FIRST = PUBLIC / "speech-onset.json"
REPLAY = PUBLIC / "speech-replay.json"
BASES = {
    "zh": {"auto": "hard-auto", "zh": "hard", "zh_raw": "hard-raw"},
    "en": {"auto": "hard-auto", "en": "hard", "en_plus": "hard-parakeet"},
}
COMMON = "files frames units turns short speech overlapping no_reference".split()
SCORE = "hyp_units insert delete replace edits empty error_pct segments uncovered missed_time_pct missed missed_short outside median_ms p90_ms longest_ms elapsed_ms load_ms".split()
TRIALS = {
    "zh": "pad soft merge group merge-raw merge-auto merge-gain-raw quiet quiet-auto quiet-raw brief-raw wide-raw quiet-raw-first quiet-raw-gain pilot-auto pilot-zh pilot-zh_raw".split(),
    "en": "brief brief-auto quiet quiet-auto quiet-gain brief-parakeet quiet-parakeet wide-parakeet small-parakeet short-parakeet brief-parakeet-gain quiet-parakeet-gain merge-parakeet merge-parakeet-gain plain-parakeet pilot-auto pilot-en pilot-en_plus".split(),
}


def load(p):
    return json.loads(p.read_text("utf-8"))


def paired(current, previous):
    if set(current) != set(previous):
        raise ValueError("changed recordings")
    result = Counter(improved=0, tied=0, worse=0)
    for k, value in current.items():
        result[
            "improved" if value < previous[k] else "worse" if value > previous[k] else "tied"
        ] += 1
    return result


def first(lang, split):
    folder = SCORES / lang / split
    candidates = BASES[lang]
    names = [*candidates.values(), "plain", *(TRIALS[lang] if split == "dev" else []), *candidates]
    reference = {}
    rows = {}
    initial = {}
    for label in names:
        file = label
        if label in candidates:
            file = ("second-" if split == "dev" else "checked-") + label
        row = load(folder / (file + ".json"))
        key = {k: row[k] for k in COMMON}
        if reference and key != reference:
            raise ValueError("changed reference")
        reference = key
        values = {k: row[k] for k in SCORE}
        if lang == "zh":
            values["digit_folded"] = row["digit_folded"]
        if label in candidates:
            values["vs_fixed"] = paired(row["per_file"], initial[candidates[label]])
            values["overlap"] = row["overlap_groups"]
            if split == "dev" and (folder / ("checked-" + label + ".json")).exists():
                later = load(folder / ("checked-" + label + ".json"))
                if any(
                    later[k] != v
                    for k, v in row.items()
                    if k not in ("decoder", "load_ms", "elapsed_ms")
                ):
                    raise ValueError("changed development output")
        else:
            initial[label] = row["per_file"]
        rows[label] = values
    return {"reference": reference, "arms": rows}


def long_group(lang, mode):
    names = [r["id"] for r, _, _ in recordings() if r["language"] == lang]
    rows = {}
    totals = Counter()
    lengths = []
    elapsed = 0
    for name in names:
        content = load(SCORES / "long" / mode / (name + ".json"))
        item = content["totals"]
        rows[name] = item["edits"]
        totals.update(item)
        lengths.extend(content["spans"])
        elapsed += content["elapsed_ms"]
    return {**summary(totals, lengths), "elapsed_ms": elapsed}, rows


def build(replay):
    result = {
        "sources": sha(SOURCE),
        "complete_sources": sha(LONG),
        "decoder": sha(Path(speech_decode.__file__)),
        "sets": {},
    }
    if replay:
        for split in ["train", "external"]:
            result["sets"]["en_" + split] = first("en", split)
        result["complete"] = {}
        for lang, arms in (("zh", ["hard", "auto", "zh_raw"]), ("en", ["hard", "auto", "en_plus"])):
            group = result["complete"][lang] = {}
            for arm in arms:
                group[arm], files = long_group(lang, arm)
                if arm == "hard":
                    baseline = files
                else:
                    group[arm]["vs_fixed"] = paired(files, baseline)
    else:
        result["controls"] = load(SCORES / "noise.json")
        for lang in BASES:
            for split in ("dev", "test"):
                result["sets"][lang + "_" + split] = first(lang, split)
    return result


def require(test):
    if not test:
        raise ValueError("invalid speech report")


def verify(row):
    require(row["units"] > 0 and row["files"] > 0)
    require(row["delete"] + row["insert"] + row["replace"] == row["edits"])
    require(row["units"] - row["delete"] + row["insert"] == row["hyp_units"])
    require(row["error_pct"] == round(row["edits"] * 100 / row["units"], 2))
    require(row["missed_time_pct"] == round(row["uncovered"] * 100 / row["speech"], 2))
    require(0 <= row["uncovered"] <= row["speech"] <= row["frames"])
    require(0 <= row["missed_short"] <= row["short"] <= row["turns"])
    require(row["missed_short"] <= row["missed"] <= row["turns"])
    require(0 <= row["median_ms"] <= row["p90_ms"] <= row["longest_ms"])
    if "vs_fixed" in row:
        require(sum(row["vs_fixed"].values()) == row["files"])
    if "overlap" in row:
        for key in ("units", "files", "edits"):
            require(sum(g.get(key, 0) for g in row["overlap"].values()) == row[key])


def validate(data, replay=False):
    require(data["sources"] == sha(SOURCE) and data["complete_sources"] == sha(LONG))
    require(re.fullmatch("[0-9a-f]{64}", data["decoder"]))
    expected = {"en_train", "en_external"} if replay else {"en_test", "en_dev", "zh_test", "zh_dev"}
    require(set(data["sets"]) == expected)
    for name, group in data["sets"].items():
        lang, split = name.split("_")
        values = group["reference"]
        require(set(values) == set(COMMON) and values["files"] == SPLITS[lang][split])
        arms = group["arms"]
        expected = {*BASES[lang], *BASES[lang].values(), "plain"}
        if split == "dev":
            expected.update(TRIALS[lang])
        require(set(arms) == expected)
        for key, arm in arms.items():
            fields = set(SCORE)
            if lang == "zh":
                fields.add("digit_folded")
            if key in BASES[lang]:
                fields.update(("overlap", "vs_fixed"))
            require(set(arm) == fields)
            verify({**values, **arm})
    if replay:
        for lang, arms in data["complete"].items():
            refs = set()
            for row in arms.values():
                require(row["files"] == {"zh": 5, "en": 7}[lang])
                require(
                    row["frames"]
                    == sum(r["frames"] for r, _, _ in recordings() if r["language"] == lang)
                )
                refs.add(tuple(row[k] for k in COMMON))
                verify(row)
            require(len(refs) == 1)
    else:
        controls = data["controls"]
        for key, count in (("before", 7), ("after", 0)):
            require(set(controls[key]) == set(speech_decode.MODES))
            require(sum(bool(n) for m in controls[key].values() for n in m.values()) == count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", choices=["onset", "replay"])
    args = parser.parse_args()
    files = list(assets())
    require(
        len(files) == 115
        and len({d for p, d, _, _ in files if re.fullmatch("[0-9a-f]{64}", d)}) == 115
    )
    require(len(list(recordings())) == 12)
    if args.write:
        replay = args.write == "replay"
        data = build(replay)
        validate(data, replay)
        with (REPLAY if replay else FIRST).open("x") as f:
            json.dump(data, f, indent=2)
            f.write("\n")
    validate(load(FIRST))
    if REPLAY.is_file():
        validate(load(REPLAY), True)
    print("Verified pinned metadata and paired speech tables without raw recordings.")


if __name__ == "__main__":
    main()
