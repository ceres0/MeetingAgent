"""Replay *previous* panels only. Check the 60.61% reference on the actual API."""

from collections import Counter
from unittest.mock import patch

from meeting_agent.studio import claim_guard
from meeting_agent.studio.relation_safety import checked
from meeting_agent.studio.semantic_policy import choose
from scripts.public_eval.confirm_runner import cohort
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_replay import numbers
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.route_generate import panel
from scripts.public_eval.route_replay import observed
from scripts.public_eval.semantic_runner import HOME, save

MODES = {"candidate": choose, "safety": checked}


def recount(r):
    row = r | {"before_notice": r["notice"]}
    for k, method in MODES.items():
        row[k], row[k + "_notice"] = r["before"], r["notice"]
        if r["before"] == "pass" and r["status"] == "ok":
            choice = method(r["source"], r["claim"])
            if choice.action == "withhold":
                row[k] = choice.issue
            elif choice.action == "remind":
                row[k + "_notice"] = True
    return row


def main():
    f = HOME / "prior.json"
    require(
        sha(f.read_bytes()) == load(PUBLIC / "semantic-calibration.json")["input"], "different data"
    )
    rows = [recount(r) for r in load(f)]
    groups = {
        "all": rows,
        "enterprise": [r for r in rows if r["domain"] in ("issuer", "pdf", "web")],
        "other": [r for r in rows if r["domain"] not in ("issuer", "pdf", "web")],
        **{k: [r for r in rows if r["batch"] == k] for k in sorted({r["batch"] for r in rows})},
    }
    with cohort():
        pairs = panel()[1]
    for rec, (data, (model, raw, status, claim)) in zip(
        groups["confirm"], [(s, p) for s, items in pairs for p in items], strict=True
    ):
        require(
            (data[-1], claim, model, status)
            == tuple(rec[k] for k in ("source", "claim", "model", "status")),
            "different answers",
        )
        for name, method in MODES.items():
            with patch.object(claim_guard, "choose", method):
                require(observed(rec["source"], raw)[0] == rec[name], "different service outcome")
    result = {}
    for group, items in groups.items():
        result[group] = {
            "scores": {k: numbers(items, k) for k in ["before", *MODES]},
            "additional": {
                k: dict(Counter(r[k] + "." + r["label"] for r in items if r["before"] != r[k]))
                for k in MODES
            },
        }
        print(
            group, [(r["miss"], r["false"], r["usable"]) for r in result[group]["scores"].values()]
        )
    save(PUBLIC / "semantic-history.json", result)


if __name__ == "__main__":
    main()
