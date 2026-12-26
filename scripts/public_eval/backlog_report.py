"""Reconcile prior approval receipts, action ids, page counts and observations offline."""

import argparse
import json

from scripts.public_eval.field_archive import OUT, PUBLIC, sha

SOURCE = PUBLIC / "chronology.json"
OUTPUT = PUBLIC / "earlier-tasks.json"
ARMS = ("baseline", "queue", "release", "final")
GROUPS = ("i18n", "apa")


def read(path):
    return json.loads(path.read_text("utf-8"))


def ensure(test):
    if not test:
        raise ValueError("unexpected earlier task measurement")


def validate(data):
    old = read(SOURCE)["final"]
    ensure(data["prior"] == sha(SOURCE))
    for leg in ARMS:
        for group in GROUPS:
            v = data[leg][group]
            reference = old[group]
            ensure(all(v[k] == reference[k] for k in ("observations", "selection")))
            r = v["backlog"]
            ensure(r["active"] == v["counts"]["local"] == reference["counts"]["local"])
            ensure(r["recent"] + r["older"] == r["active"])
            ensure(r["early_with_notices"] + r["early_no_notice"] == r["older"])
            ensure(r["early_closed"] + r["early_reopened"] == r["early_with_notices"])
            ensure(0 <= r["early_with_notices"] <= r["tasks_with_notices"] <= r["later_notices"])
            if leg == "baseline":
                continue
            ensure(all(r[k] == v for k, v in data["baseline"][group]["backlog"].items()))
            ensure(r["pages"] == (r["covered"] + 19) // 20)
            ensure(r["first_page"] == min(20, r["older"]))
            ensure(r["covered"] == r["older"] == r["filters"]["all"])
            ensure(
                r["shown"]
                == r["linked"]
                == r["lead"]
                == r["filters"]["observed"]
                == r["early_with_notices"]
            )
            ensure(
                r["filters"]["unmatched"] == r["early_no_notice"]
                and r["filters"]["blocked"] == r["early_blocked"]
            )
            ensure(0 <= r["options"] <= r["lead"] and r["documents"] <= r["meetings"])
            ensure(r["first_ms"] > 0 and r["median_ms"] > 0)
            ensure(not r.get("other") and not r.get("mismatch"))
            ensure(
                all(
                    r[k] == v
                    for k, v in data["queue"][group]["backlog"].items()
                    if not k.endswith("_ms")
                )
            )
    result = {
        k: sum(data["final"][g]["backlog"][k] for g in GROUPS)
        for k in ("active", "older", "linked", "options", "pages", "early_no_notice")
    }
    ensure(result["active"] == 329 and result["linked"] == 246)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    data = (
        {"prior": sha(SOURCE), **{name: read(OUT / "backlog" / f"{name}.json") for name in ARMS}}
        if args.write
        else read(OUTPUT)
    )
    total = validate(data)
    if args.write:
        OUTPUT.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("checked older simulated approvals and independent observations", total)


if __name__ == "__main__":
    main()
