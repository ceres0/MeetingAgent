"""Replay earlier *public* replies on 1.51. No new issuer data is read."""

from collections import Counter
from contextlib import nullcontext

from meeting_agent import __version__
from scripts.public_eval.confirm_runner import cohort as third
from scripts.public_eval.enterprise_archive import WORK, canonical, load, sha
from scripts.public_eval.enterprise_modes import BATCHES, arm
from scripts.public_eval.route_generate import panel
from scripts.public_eval.route_replay import observed
from scripts.public_eval.transfer_runner import cohort as second

HOME = WORK.parent / "semantic-v1"
DATA = HOME / "prior.json"


def records():
    for batch in BATCHES:
        original = arm(batch, False)[0]
        strict = arm(batch, True)[0]
        for v, w in zip(original, strict, strict=True):
            if v["id"] != w["id"]:
                raise ValueError("unpaired earlier data")
            yield {**v, "strict": w["before"], "batch": batch}
    for name, scope in [("route", nullcontext()), ("transfer", second()), ("confirm", third())]:
        previous = load(WORK.parent / f"{name}-v1" / "test-candidate.json")
        with scope:
            samples = panel()[1]
        for i, (row, pair) in enumerate(samples):
            for j, (model, raw, _state, text) in enumerate(pair):
                rec = previous[2 * i + j]
                if rec["source"] != row[-1] or rec["claim"] != text or rec["model"] != model:
                    raise ValueError("prior reading mismatch")
                policy, warning, _ = observed(row[-1], raw)
                hard = observed(row[-1], raw, strict=True)[0]
                if name == "confirm" and policy != rec["normal"][0]:
                    raise ValueError("reference drift")
                yield {
                    k: rec[k]
                    for k in (
                        "key",
                        "id",
                        "model",
                        "claim",
                        "source",
                        "status",
                        "label",
                        "domain",
                        "copy",
                        "short",
                    )
                } | {
                    "before": policy,
                    "notice": warning,
                    "strict": hard,
                    "batch": name,
                    "stage": name,
                }


def main():
    if __version__ != "1.51.0":
        raise ValueError("use the 1.51 baseline checkout")
    rows = list(records())
    if len(rows) != 2146 or set(Counter(x["key"] for x in rows).values()) != {2}:
        raise ValueError("incomplete development data")
    HOME.mkdir(exist_ok=True, parents=True, mode=0o700)
    payload = canonical(rows)
    if DATA.exists() and DATA.read_bytes() != payload:
        raise ValueError("preserve historical replay")
    DATA.write_bytes(payload)
    print(len(rows), sha(payload))
    for name in dict.fromkeys(r["batch"] for r in rows):
        group = [r for r in rows if r["batch"] == name]
        print(
            name,
            Counter(r["label"] for r in group),
            Counter(r["label"] for r in group if r["before"] == "pass" and not r["copy"]),
        )


if __name__ == "__main__":
    main()
