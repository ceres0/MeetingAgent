"""Registered before any fifth-panel generation. Integer tests use the same denominator."""

from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.owner_metrics import within

PAIRED = ("base", "current", "safe", "candidate")
HISTORICAL = {"first", "second", "third", "fourth_single", "fourth_all"}
EXTRAS = (
    "balanced",
    "strict",
    "current_balanced",
    "current_strict",
    "candidate_balanced",
    "candidate_strict",
)


def targets(score):
    return sum(score["by_kind"][k][0] for k in "TC")


def checks(stage, data, shared, requests, costs, history):
    require(stage in {"safe", "candidate"} and set(history) == HISTORICAL, "incomplete constraints")
    new = data[stage]
    useful = "only_supported_and_useful"
    rules = {}
    for arm in ("base", "current"):
        old = data[arm]
        n = requests[arm]["requests"]
        require(
            old["n"] == new["n"] and old["R"] == new["R"] and n == requests[stage]["requests"],
            "unpaired requests",
        )
        policy = {
            "within_budget": within(new, old),
            "agreed_within_budget": within(shared[stage], shared[arm]),
            "usable": 100 * (requests[arm][useful] - requests[stage][useful]) <= 2 * n,
            "cost": costs[stage]["requests"] == costs[arm]["requests"] == n
            and costs[stage]["nli"] == costs[stage]["extra_generation"] == 0,
        }
        if stage == "candidate":
            policy.update(
                recall=new["miss"] < old["miss"],
                accuracy=new["errors"] < old["errors"],
                both=targets(new) < targets(old),
                roles=new["by_kind"]["T"][0] <= old["by_kind"]["T"][0],
                causal=new["by_kind"]["C"][0] <= old["by_kind"]["C"][0],
                implied=new["types"]["暗因"][0] <= old["types"]["暗因"][0],
                actor=new["types"]["主体"][0] <= old["types"]["主体"][0],
            )
        elif arm == "base":
            policy["recall"] = new["miss"] < old["miss"]
        else:
            policy.update(
                recall=new["miss"] <= old["miss"], accuracy=new["errors"] <= old["errors"]
            )
        rules[arm] = policy
    rules["history"] = {k: within(history[k][stage], history[k]["base"]) for k in sorted(history)}
    if stage == "safe":
        rules["history"]["repair"] = any(
            not within(v["current"], v["base"]) and within(v["safe"], v["base"])
            for v in history.values()
        )
    return rules


def select(tests):
    for s in ("candidate", "safe"):
        require(
            set(tests[s]) == {"base", "current", "history"} and all(tests[s].values()),
            "missing gate",
        )
        if all(all(q.values()) for q in tests[s].values()):
            return s
    return "current"
