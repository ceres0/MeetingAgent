"""Produce an offline cost sensitivity view from recorded, aggregate counts."""

import argparse
import json
from pathlib import Path

from scripts.public_eval.enterprise_archive import PUBLIC, load, sha
from scripts.public_eval.enterprise_verify import require

VIEW = Path(__file__).with_name("choice_view.html")
OUT = PUBLIC.parent / "review-lab.html"
STUDIES = (
    ("operators", "第十九批", "1.94", "1.92", ("reconciled", "considered", "guarded_review")),
    ("briefings", "第十八批", "1.92", "1.90", ("compared", "measured", "reserved_pair")),
    ("roundtables", "第十七批", "1.90", "1.88", ("traced", "careful_trace", "narrow_trace")),
    ("dialogues", "第十六批", "1.88", "1.86", ("grounded", "corroborated_topic", "cautious_topic")),
    ("industry", "第十五批", "1.86", "1.84", ("targeted", "corroborated", "conservative_review")),
    ("summit", "第十四批", "1.84", "1.82", ("investigate", "corroborate", "precise_review")),
    ("executive", "第十三批", "1.82", "1.80", ("attributed", "deliberate", "limited")),
    ("trio", "第十二批", "1.80", "1.78", ("confirming", "tempered", "reserved")),
    ("turns", "第十一批", "1.78", "1.76", ("linked", "guarded", "sparse")),
    ("round", "第十批", "1.76", "1.74", ("responsive", "cautious", "restricted")),
    ("scope", "第九批", "1.74", "1.72", ("contextual", "careful", "narrow")),
    ("balance", "第八批", "1.72", "1.70", ("adaptive", "prudent", "precise")),
    ("anchor", "第七批", "1.70", "1.68", ("aligned", "guarded", "only_proofs")),
)


def summary(item):
    key, title, edition, previous, arms = item
    path = PUBLIC / (key + "-evaluation.json")
    data = load(path)
    receipt = load(PUBLIC / (key + "-delivery.json"))
    require(
        sha(path.read_bytes()) == receipt["input" if key == "anchor" else "study"]
        and data["selected"] == receipt["selected"]
        and data["scores"][data["selected"]] == receipt["scores"],
        "version choice mismatch",
    )
    methods = {
        "old": "1.56 参照",
        "previous": previous + " 参照",
        **dict(
            zip(
                arms,
                ("自主 · 完整", "自主 · 谨慎", "直接证据" if key == "anchor" else "自主 · 保守"),
                strict=True,
            )
        ),
        "uniform": "固定 2.0",
        "uniform_high": "固定 2.6" if key == "anchor" else "固定 2.5",
        "balanced": "原平衡",
        "strict": "原严格",
        "new_strict": "候选严格",
    }
    if key != "anchor":
        methods["recover_only"] = "恢复与硬检查"

    if key == "trio":
        methods.update(
            screen_only="不做署名复查",
            linked="复验 1.77 完整",
            guarded="复验 1.77 谨慎",
            sparse="复验 1.77 保守",
        )

    if key == "executive":
        methods.update(
            confirming="复验 1.79 完整",
            no_contrast="关闭主体和关联检查",
            no_recovery="关闭署名复查",
            no_numeric="关闭数字拆分",
            flat="固定 1.25",
        )

    if key == "industry":
        methods.update(
            investigate="复验 1.83 完整",
            no_organization="关闭执行机构核对",
            no_qualifier="关闭保留范围复核",
        )
    if key in ("dialogues", "roundtables", "briefings", "operators"):
        methods.update(
            targeted="复验 1.85 完整",
            fixed_both="双分数固定 1.25",
            base_only="关闭议题对齐",
            no_context="关闭问句拆分",
            no_proof="关闭独立来源复查",
            no_limit="关闭约数限制",
            no_organization="关闭执行机构核对",
            no_qualifier="关闭保留范围复核",
        )
    if key in ("roundtables", "briefings", "operators"):
        del methods["targeted"]
        methods.update(
            grounded="复验 1.87 完整",
            no_router="关闭分项判断",
            no_discourse="关闭对话关系检查",
            no_second="关闭第二次对齐",
            joint_low="新分数固定 1.5",
            joint="新分数固定 2.0",
            joint_high="新分数固定 2.5",
        )
    if key in ("briefings", "operators"):
        del methods["grounded"]
        methods.update(
            traced="复验 1.89 完整",
            single_low="双向比对固定 1.5",
            single="双向比对固定 2.0",
            single_high="双向比对固定 2.5",
            no_further="关闭补充核对",
            no_appeal="关闭反向核对",
            no_witness="关闭补充证据",
        )
    if key == "operators":
        for k in ("traced", "no_further", "no_appeal", "no_witness"):
            del methods[k]
        methods.update(
            compared="复验 1.91 首选",
            cautious_fixed="复议固定 0",
            mid_fixed="复议固定 0.5",
            wide_fixed="复议固定 1.0",
            no_context_gate="复议固定 1.5",
            keep_stops="关闭新增放回",
            no_direct="关闭角色与目的检查",
            no_grammar="关闭语法歧义复议",
        )
    if key == "summit":
        methods["attributed"] = "复验 1.81 完整"
    if key in ("summit", "industry", "dialogues", "roundtables", "briefings", "operators"):
        methods.update(
            flat="固定 1.25",
            no_probe="关闭分句复核",
            no_byline="关闭多方署名核对",
            old_numeric="沿用原数值隔离",
            no_numeric="关闭分项保留",
            no_recovery="关闭署名复查",
        )

    def part(basis):
        scope = data[basis].copy()
        if key == "turns":
            require(scope.pop("exhaustive") == scope["linked"], "different forced execution")

        if key in (
            "trio",
            "executive",
            "summit",
            "industry",
            "dialogues",
            "roundtables",
            "briefings",
            "operators",
        ):
            require(
                scope.pop("current") == scope["previous"]
                and scope.pop("exhaustive") == scope[arms[0]],
                "inconsistent deployed or exhaustive result",
            )
        ref = scope["previous"]
        require(set(methods) == set(scope), "missing method")
        require(
            all(
                0 <= v["miss"] <= v["R"] == ref["R"] and 0 <= v["false"] <= v["A"] == ref["A"]
                for v in scope.values()
            ),
            "unequal denominators",
        )
        extra = {}
        for name, v in scope.items():
            by_kind = {k: v["types"][k] for k in ("主体", "暗因", "发言", "共识")}
            require(
                all(0 <= miss <= n == ref["types"][k][1] for k, (miss, n) in by_kind.items())
                and sum(miss for miss, n in by_kind.values()) <= v["miss"],
                "invalid subcategory",
            )
            extra[name] = by_kind
        return dict(
            extra=extra,
            harm=ref["R"],
            safe=ref["A"],
            observed={m: [v["miss"], v["false"]] for m, v in scope.items()},
        )

    interval = None
    if key in ("industry", "dialogues", "roundtables", "briefings", "operators"):
        interval = load(PUBLIC / (key + "-intervals.json"))
        require(
            interval["study"] == sha(path.read_bytes())
            and interval["selected"] == data["selected"],
            "stale paired comparison",
        )
        for basis, candidates in interval["paired"].items():
            require(
                set(candidates) == set(arms) and basis in ("scores", "shared"), "unregistered study"
            )
            for arm, comparisons in candidates.items():
                for reference, result in comparisons.items():
                    a, b = data[basis][arm], data[basis][reference]
                    require(
                        result["total"]
                        == [a["R"], a["A"], a["miss"] - b["miss"], a["false"] - b["false"]]
                        and 0 <= result["joint"] <= result["eligible"] <= interval["draws"],
                        "inconsistent comparison",
                    )
    return dict(
        interval=interval,
        key=key,
        title=title,
        edition=edition,
        previous=previous,
        methods=methods,
        full=arms[0],
        shipped=data["selected"],
        windows=data["windows"],
        requests=data["requests_total"],
        main=part("scores"),
        both=part("shared"),
    )


def render(studies=STUDIES):
    data = [summary(item) for item in studies]
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    require("<" not in raw and VIEW.read_text().count("COUNTS_HERE") == 1, "unexpected data")
    return VIEW.read_text(encoding="utf-8").replace("COUNTS_HERE", raw)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    built = render()
    if args.write:
        OUT.write_text(built, encoding="utf-8")
    require(OUT.read_text(encoding="utf-8") == built, "stale budget view")
    print("verified", len(STUDIES), "studies and both sets of readers")
