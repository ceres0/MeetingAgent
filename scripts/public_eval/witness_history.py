"""Reconcile all earlier actions, including both denominators of the fourth study."""

from scripts.public_eval import (
    bullet_report,
    bullet_wire,
    cross_report,
    exchange_report,
    link_ledger,
    owner_report,
)
from scripts.public_eval.bullet_service import INVALID
from scripts.public_eval.cross_report import set_mode
from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import stats
from scripts.public_eval.witness_gate import PAIRED
from scripts.public_eval.witness_service import path


def read(released=None):
    modes = (*PAIRED, "release") if released else PAIRED
    results = {m: load(path(m, "history")) for m in modes}
    panels = {
        "first": [
            r for r in exchange_report.read(exchange_report.verify(), True) if r["arm"] == "prior"
        ],
        "second": cross_report.read(True),
        "third": owner_report.data(),
    }
    for r in panels["first"]:
        r.update(grade=r["kind"], detail="")
    for r, t in zip(panels["second"], load(PUBLIC / "cross-subtypes.json")["types"], strict=True):
        r["detail"] = t
    fourth = bullet_report.verified_pairs(
        link_ledger.data(), load(bullet_wire.READINGS), load(bullet_wire.SECOND)
    )
    for mode, block in results.items():
        require(set(block) == set(panels) | {"fourth"}, "unaccounted panel")
        if mode in ("base", "current"):
            stamp = "base" if mode == "base" else "release"
            before = load(PUBLIC / f"link-history-{stamp}.json")
            require({k: block[k] for k in panels} == before, "lost the original service history")
            old = load(PUBLIC / f"bullet-{stamp}.json")
            require(
                block["fourth"] == {"inputs": old["input"], "actions": old["entries"]},
                "different fourth baseline",
            )
        if mode == "release":
            require(block == results[released], "change in old replay")
        for k, rows in panels.items():
            require(block[k]["inputs"] == results["base"][k]["inputs"], "different inputs")
            for r, a in zip(rows, block[k]["actions"], strict=True):
                set_mode(r, mode, a)
        require(
            block["fourth"]["inputs"] == load(bullet_wire.trial.GRADE)["pack"], "fourth panel input"
        )
        for reply, (status, codes) in zip(fourth, block["fourth"]["actions"], strict=True):
            require(
                (status == "ok" and codes) or (status in INVALID and all(x == 1 for x in codes)),
                "invalid refusal",
            )
            for item, a in zip(reply["statements"], codes, strict=True):
                set_mode(item, mode, a)
    panels["fourth_all"] = [x for r in fourth for x in r["statements"]]
    panels["fourth_single"] = [r["statements"][0] for r in fourth if len(r["statements"]) == 1]
    require(
        [len(v) for v in panels.values()] == [310, 286, 252, 475, 189],
        "incorrect original panel sizes",
    )
    return {
        "modes": {k: {m: stats(rows, m) for m in modes} for k, rows in panels.items()},
        "digests": {m: sha(path(m, "history").read_bytes()) for m in modes},
    }


if __name__ == "__main__":
    for k, panel in read()["modes"].items():
        print(
            k,
            {
                m: [s["miss"], s["false"], s["by_kind"]["T"][0], s["types"]["暗因"][0]]
                for m, s in panel.items()
            },
        )
