"""Run only after all reference and response votes are locked. No external gateway."""

import argparse

from meeting_agent.studio import generation_mode
from scripts.public_eval import coverage_ballots as ballots
from scripts.public_eval import coverage_report as report
from scripts.public_eval import coverage_service as service
from scripts.public_eval import coverage_wire as wire
from scripts.public_eval.bullet_service import actions
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_service import Recorded
from scripts.public_eval.semantic_runner import save

DELIVERY = PUBLIC / "coverage-delivery.json"


def delivery(runs, choice, local, receipts):
    require(choice == generation_mode.SELECTION, "release switch")
    checks = []
    for i in range(len(local)):
        use = ("fixed" if local[i] else "context") if choice == "auto" else choice
        task = runs[use][i]
        packet, result, _ = task.projected(use)
        doc, req = wire.config(task.source)
        gateway = Recorded(packet)
        plan = generation_mode.prepare(doc, req, gateway, "probe")
        expected = int(use != "fixed")
        require(plan.preview["max_requests"] == expected, "route")
        approved = generation_mode.ApprovedTool(
            **req.model_dump(),
            allow_cloud=bool(expected),
            request_key="delivery",
            preview_hash=plan.preview["preview_hash"],
        )
        confirmed = generation_mode.prepare(doc, approved, gateway, "probe")
        require(confirmed.preview == plan.preview, "preview drift")
        try:
            answer = generation_mode.generate(gateway, doc, approved, confirmed, lambda _: None)
        except service.AgentError as err:
            outcome = [err.code, [1] * len((result or {}).get("items", []))]
        else:
            require(answer["requests"] == expected and result is not None, "receipt")
            confirmed.masker.restore(result, "ask", {t["id"]: t for t in confirmed.turns})
            outcome = ["ok" if result["items"] else "empty", actions(result["items"], answer)]
        require(gateway.calls == expected and outcome == receipts[use][i], "delivery drift")
        checks.append(use)
    save(DELIVERY, dict(out=sha(report.OUT.read_bytes()), routes=checks))
    print(len(checks), "exact request and decision matches")


def replay(shipping):
    wire.check()
    votes = load(ballots.VOTES)
    items, ids, local, costs = ballots.pack()
    require(
        votes["content"] == sha(canonical(items))
        and ids == votes["ids"]
        and costs == votes["costs"]
        and local == votes["local"],
        "changed responses",
    )
    runs, _ = service.trials()
    if shipping:
        delivery(runs, load(report.OUT)["choice"], local, load(report.RUN)["actions"])
        return
    decisions = {m: [list(job.play(m)) for job in batch] for m, batch in runs.items()}
    cost = {
        k: [[j.stream["input"], j.stream["output"]] for j in runs[mode]]
        for k, mode in (("legacy", "legacy"), ("index", "context"))
    }
    save(report.RUN, dict(ballots=sha(ballots.VOTES.read_bytes()), tokens=cost, actions=decisions))
    print(sum(len(v) for v in decisions.values()), "complete service replays")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shipping", action="store_true")
    replay(parser.parse_args().shipping)
