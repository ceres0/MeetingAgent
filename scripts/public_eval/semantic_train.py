"""Fit and validate a structural relation scorer without including any new blind replies."""

import json
from collections import Counter

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score

from meeting_agent.studio.claim_edges import bind
from meeting_agent.studio.support_graph import observation as describe
from scripts.public_eval.semantic_judge import HOME, ROOT, eligible


def controls():
    """Paired interventions: identical nouns do not guarantee the same relation."""
    for i, (x, y, z) in enumerate(
        [
            ("出货减少", "仓库闲置", "营业收入"),
            ("油价上涨", "运输成本上升", "运价"),
            ("采购延期", "设备推迟交付", "存货"),
            ("门店改造", "客流量下降", "订单"),
            ("业务转型", "人员调整", "客户数量"),
            ("市场回暖", "成交量增加", "合同"),
            ("客户验收", "尾款到账", "服务收入"),
            ("项目延期", "收入减少", "费用"),
        ]
    ):
        a, b = ("东区团队", "西区团队") if i % 2 else ("财务部", "工程部")
        amount = f"{i + 11}%"
        for src, yes, no in [
            (x + "。" + y, y, x + "导致" + y),
            (x + "导致" + y, y + "源于" + x, y + "导致" + x),
            (a + "向" + b + "提供服务", a + "给" + b + "提供服务", b + "向" + a + "提供服务"),
            (a + "负责项目审核，" + b + "负责运输", a + "负责项目审核", b + "负责项目审核"),
            (a + "承担评估工作，" + b + "提供检测服务", b + "提供检测服务", a + "提供检测服务"),
            (a + "新增合同占比为" + amount, a + "新增合同占比" + amount, a + "合同占比" + amount),
            (z + "预计增长" + amount, z + "预期增长" + amount, z + "增长" + amount),
            ("项目资金计划由" + a + "提供", "项目资金拟由" + a + "提供", "项目资金由" + a + "提供"),
        ]:
            for claim, target in [(no, 1), (yes, 0)]:
                yield "会议提到，" + src + "。", claim + "。", target


def observation(s, t):
    return describe(s, t, list(bind(s, t)))


def fit():
    examples = [r for r in json.loads((HOME / "prior.json").read_text()) if eligible(r)]
    synth = list(controls())
    design = [observation(r["source"], r["claim"]) for r in examples] + [
        observation(s, t) for s, t, _ in synth
    ]
    n = len(examples)
    vect = DictVectorizer(sparse=False)
    x = vect.fit_transform(design)
    names = vect.get_feature_names_out()
    y = np.array([r["label"] for r in examples] + ["R" if label else "A" for _, _, label in synth])
    groups = np.array([r["batch"] for r in examples] + ["controls"] * len(synth))
    marked = np.array(["candidate" in d for d in design])

    def experiment(control_weight):
        w = np.ones(len(y))
        w[n:] = control_weight

        def learn(keep):
            train = keep & (y != "U") & (w > 0)
            model = LogisticRegression(C=1.0, random_state=101, max_iter=1000, tol=1e-7)
            model.fit(x[train], y[train] == "R", sample_weight=w[train])
            return model

        z = np.zeros(n)
        for batch in sorted(set(groups[:n])):
            test = groups[:n] == batch
            z[test] = learn(groups != batch).decision_function(x[:n][test])
        model = learn(np.ones(len(y), bool))
        coef = {
            name: round(float(value), 6)
            for name, value in zip(names, model.coef_[0], strict=True)
            if abs(value) > 1e-6
        }
        coef["bias"] = round(float(model.intercept_[0]), 6)
        valid = y[:n] != "U"

        def counts(values):
            return {
                str(t): {k: int(((values >= t) & (y[:n] == k)).sum()) for k in "RAU"}
                for t in (-2, -1, 0, 0.5, 1, 1.5, 2, 2.5, 3)
            }

        return (
            {
                "auc": round(roc_auc_score(y[:n][valid] == "R", z[valid]), 4),
                "ap": round(average_precision_score(y[:n][valid] == "R", z[valid]), 4),
                "free": counts(z),
                "matched": counts(np.where(marked[:n], z, -100)),
                "fit": counts(np.where(marked[:n], model.decision_function(x[:n]), -100)),
            },
            coef,
            z,
        )

    report = {
        "controls": len(synth),
        "n": n,
        "target": dict(Counter(y[:n].tolist())),
        "variants": {},
    }
    for key, w in [("real", 0), ("half", 0.5), ("paired", 1), ("strong", 3)]:
        result, weights, z = experiment(w)
        report["variants"][key] = result
        print(
            key,
            result["auc"],
            result["ap"],
            result["matched"]["0"],
            result["matched"]["-1"],
            result["fit"]["0"],
        )
        (HOME / f"{key}.json").write_text(json.dumps(weights, sort_keys=True))
        np.save(HOME / f"{key}-oof.npy", z)
    out = ROOT / "docs/studio/field-validation/semantic-model.json"
    if out.exists() and json.loads(out.read_text()) != report:
        raise ValueError("preserve earlier results")
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    fit()
