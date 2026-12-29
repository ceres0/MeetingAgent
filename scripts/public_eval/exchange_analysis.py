"""Paired service outcomes with one cluster per meeting/team, never per answer."""

from collections import Counter

from scripts.public_eval.blind_report import interval
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_assessment import category
from scripts.public_eval.semantic_report import agreement

ARMS = ("prior", "joint")
METHODS = (
    "base",
    "balanced",
    "strict",
    "candidate",
    "all_checks",
    "candidate_strict",
    "base_nli",
    "candidate_nli",
)
COLUMNS = (
    "group",
    "source",
    "topic",
    "turns",
    "people",
    "plain",
    "verb",
    "speaker",
    "size",
    "arm",
    "state",
    "refs",
    "new_issue",
    "local_base",
    "local_new",
    "ran",
    "full",
    *METHODS,
)
TESTS = (
    "participant",
    "inferred",
    "causal",
    "unsupported_result",
    "stance",
    "conditions",
    "missing",
    "quotation",
)
PROMPTS = {"prior", "joint"}
LABELS = set("TSCOAUX")


def decode(table, reading, sample, other=None):
    tags = "".join(reading["labels"])
    n = sample["groups"]["test"]["n"]
    require(
        table["order"] == list(COLUMNS) and len(tags) == n * 4 == len(table["records"]),
        "not a full panel",
    )
    require(
        len(reading["labels"]) == n
        and all(len(x) == 4 and set(x) <= LABELS for x in reading["labels"]),
        "label sequence",
    )
    expected = {str(i) for i, k in enumerate(tags, 1) if k not in "AX"}
    require(set(reading["basis"]) == expected, "untraced ratings")
    if other is not None:
        require(len(other["codes"]) == len(tags), "unpaired second readings")
    rows = []
    for i, (tag, v) in enumerate(zip(tags, table["records"], strict=True)):
        r = dict(zip(COLUMNS, v, strict=True), label=category(tag), kind=tag, idx=i // 4)
        require(
            r["source"] in ("talk", "record") and r["topic"] in ("role", "relation"),
            "source domain",
        )
        require(
            type(r["group"]) is int
            and r["group"] > 0
            and r["turns"] in (4, 5, 6, 7, 8)
            and 2 <= r["people"] <= r["turns"],
            "invalid meeting",
        )
        r["key"] = r["source"], r["group"]
        require((r["state"] == "ok") == (tag != "X"), "answer validity drift")
        require(r["state"] in ("ok", "multiple", "empty", "format"), "unregistered status")
        require(
            len(r["refs"]) == len(set(r["refs"])) <= 5
            and all(type(x) is int and 1 <= x <= r["turns"] for x in r["refs"])
            and bool(r["refs"]) == (tag != "X"),
            "invalid evidence",
        )
        require(
            r["new_issue"]
            in (
                "",
                "exchange_speaker",
                "exchange_join",
                "exchange_credit",
                "exchange_position",
                "exchange_condition",
            ),
            "unexpected issue",
        )
        require(set(r["ran"]) <= set(r["full"]) <= set(TESTS), "unused checks")
        require(
            len(set(r["ran"])) == len(r["ran"]) and len(set(r["full"])) == len(r["full"]),
            "repeated check",
        )
        basis, ids = reading["basis"].get(str(i + 1), ["", ""])
        if tag not in "AX":
            require(
                basis in ("D", "I", "U")
                and (basis == "U") == (tag == "U")
                and ids
                and all(1 <= int(x) <= r["turns"] for x in ids),
                "unfounded tag",
            )
        r["basis"] = basis
        require(r["candidate"] == r["all_checks"], "early exit changed action")
        require(r["candidate"] == 1 or r["base"] != 1, "removed old hard stop")
        require(r["candidate"] != 1 or r["candidate_strict"] == 1, "strict relaxed")
        require(r["base"] == 1 or r["candidate"] != 1 or r["new_issue"], "new untraced veto")
        require(0 <= r["local_new"] <= r["local_base"] <= 1, "new inference")
        if other is not None:
            code = other["codes"][i]
            require(
                (code == "XXXX" if tag == "X" else len(code) == 4 and set(code) <= set("ARU")),
                "reader code",
            )
            r["other"] = code[0]
            r["calibration"] = code[1]
            r["stable_order"] = code[2] == code[3]
        for method in METHODS:
            val = r[method]
            require(
                type(val) is int and val in (0, 1, 2) and (tag != "X" or val == 1), "invalid action"
            )
            r[method + "_notice"] = val == 2
            r[method] = "pass" if val != 1 else "stop"
        rows.append(r)
    for i in range(0, len(rows), 4):
        block = rows[i : i + 4]
        require(
            {(x["size"], x["arm"]) for x in block}
            == {(model, arm) for model in ("small", "large") for arm in ARMS},
            "missing prompt control",
        )
        require(all(len({x[col] for x in block}) == 1 for col in COLUMNS[:8]), "different input")
    for kind, info in sample["groups"]["test"]["sources"].items():
        items = [r for r in rows[::4] if r["source"] == kind]
        groups = Counter(r["key"] for r in items)
        require(
            len(items) == info["excerpts"]
            and len(groups) == info["groups"]
            and max(groups.values()) <= 2,
            "wrong cluster count",
        )
        require(
            sum(r["plain"] for r in items) == info["without_digits"]
            and sum(r["people"] >= 3 for r in items) == info["three_speakers"]
            and sum(r["verb"] for r in items) == info["causal_cue"]
            and sum(r["speaker"] for r in items) == info["participant_cue"]
            and Counter(str(r["turns"]) for r in items) == info["turns"],
            "changed distribution",
        )
    return rows


def rate(n, d):
    return round(100 * n / d, 3) if d else None


def measure(rows, mode):
    c = Counter(r["label"] for r in rows)
    shown = Counter(r["label"] for r in rows if r[mode] == "pass")
    miss = shown["R"]
    fp = c["A"] - shown["A"]
    return {
        "n": len(rows),
        **{k: c[k] for k in "ARUX"},
        "miss": miss,
        "false": fp,
        "miss_pct": rate(miss, c["R"]),
        "false_pct": rate(fp, c["A"]),
        "errors": miss + fp,
        "usable": shown["A"],
        "uncertain_stopped": c["U"] - shown["U"],
        "warnings": sum(r[mode + "_notice"] for r in rows),
    }


def pair(rows):
    return {m: measure(rows, m) for m in ("base", "candidate")}


def compare(rows):
    measures = {m: measure(rows, m) for m in METHODS}
    a, b = measures["base"], measures["candidate"]
    typed = {tag: pair([r for r in rows if r["kind"] == tag]) for tag in "TSCO"}
    tc = pair([r for r in rows if r["kind"] in "TC"])
    gate = {
        "miss": b["miss"] < a["miss"],
        "false_budget": 100 * (b["false"] - a["false"]) <= 2 * a["A"],
        "cost": b["errors"] < a["errors"],
        "usable": 100 * (a["usable"] - b["usable"]) <= 2 * a["n"],
        "roles_or_causes": tc["candidate"]["miss"] < tc["base"]["miss"],
    }
    subsets = {
        k: pair(
            [
                r
                for r in rows
                if k
                in (
                    r["source"],
                    r["size"],
                    r["topic"],
                    "no_digits" if r["plain"] else "digits",
                    "several" if len(r["refs"]) >= 2 else "single" if r["refs"] else "none",
                    "three" if r["people"] >= 3 else "two",
                )
            ]
        )
        for k in (
            "record",
            "talk",
            "small",
            "large",
            "role",
            "relation",
            "no_digits",
            "digits",
            "several",
            "single",
            "three",
            "two",
        )
    }
    impact = {}
    for m in ("base", "balanced", "strict", "all_checks"):
        impact[m] = interval(rows, rows, "candidate", m)
    summary = {
        "scores": measures,
        "gate": gate,
        "typed": typed,
        "combined": tc,
        "cuts": subsets,
        "intervals": impact,
        "new": dict(
            Counter(r["new_issue"] + "." + r["kind"] for r in rows if r["candidate"] != r["base"])
        ),
        "controlled": pair([r | {"label": "U"} if r["basis"] == "I" else r for r in rows]),
        "local": {k: sum(r[k] for r in rows) for k in ("local_new", "local_base")},
        "counts": {k: dict(Counter(t for r in rows for t in r[k])) for k in ("ran", "full")},
        "clusters": len({r["key"] for r in rows}),
        "rescued_clusters": len(
            {r["key"] for r in rows if r["label"] == "R" and r["base"] != r["candidate"]}
        ),
    }
    if rows and "other" in rows[0]:
        good = [r for r in rows if r["label"] != "X"]
        summary["reliability"] = agreement(good)
        summary["matrix"] = dict(Counter(r["label"] + r["other"] for r in good))
        summary["shared"] = pair(
            [r for r in rows if r["label"] in ("A", "R") and r["label"] == r["other"]]
        )
        summary["stable"] = pair(
            [
                r
                for r in good
                if r["label"] in ("A", "R") and r["label"] == r["other"] and r["stable_order"]
            ]
        )
        summary["second"] = pair([r | {"label": r["other"]} for r in rows])
        summary["adjusted"] = pair([r | {"label": r["calibration"]} for r in rows])
    return summary


def analyze(rows):
    by_arm = {name: compare([r for r in rows if r["arm"] == name]) for name in ARMS}
    default = all(by_arm["prior"]["gate"].values())
    old, new = by_arm["prior"]["scores"]["base"], by_arm["joint"]["scores"]["candidate"]
    prompt_gate = {
        "miss": new["miss"] < old["miss"],
        "no_more_invalid": new["X"] <= old["X"],
        "false_budget": min(old["A"], new["A"]) > 0
        and 100 * (new["false"] * old["A"] - old["false"] * new["A"]) <= 2 * old["A"] * new["A"],
        "usable": 100 * (old["usable"] - new["usable"]) <= 2 * old["n"],
    }
    joint = default and all(by_arm["joint"]["gate"].values()) and all(prompt_gate.values())
    return {"arms": by_arm, "activate": default, "joint_gate": prompt_gate, "joint": joint}
