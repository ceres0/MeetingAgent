"""Paired test of access to uncited context on one and the same local reader."""

import argparse
from pathlib import Path
from unittest.mock import patch

from scripts.public_eval import anchor_typeread, cross_reader, exchange_second
from scripts.public_eval import balance_wire as wire
from scripts.public_eval.cross_assessment import THRESHOLD, codes
from scripts.public_eval.enterprise_archive import PUBLIC, canonical, load, sha
from scripts.public_eval.enterprise_verify import require
from scripts.public_eval.exchange_readers import OUTCOMES, input_text
from scripts.public_eval.semantic_runner import save

TABLE = PUBLIC / "balance-context-votes.json"
RULE = """以下内容按发言顺序排列。只有标为“证据”的段落可以支持事实。
标记为“背景”的内容只允许消解代词、补全同一回答所承接的问题主题，不能补入一条独立事实。
可以结合上文确认“该方案”的名称。若批准结果仅在未引用的另一段出现，候选声称已经批准仍然缺证。
有人的问题或设想本身不能证明假设成立。"""
TRAPS = (
    ("核对发货计划", "渠道组", "本周五"),
    ("抽查门店陈列", "营销组", "明天下午"),
    ("轮换值班表", "运营部", "下周一"),
    ("检查消防演练签到表", "行政组", "月底"),
    ("跟进场地预订", "会务组", "周二"),
    ("汇总售后工单", "支持组", "周三"),
    ("編寫供應商名冊", "採購組", "下月底"),
    ("整理測試結果", "驗收組", "週四"),
    ("收集参展需求", "市场部", "下周三"),
    ("审核试点方案", "项目办", "今天下班前"),
    ("发布升级说明", "开发组", "周四下午"),
    ("检查设备清单", "保障组", "周一"),
)


def traps():
    for i, (task, owner, date) in enumerate(TRAPS):
        turns = [
            ["提问方", task + "由谁负责？"],
            ["答复方", "这项工作由" + owner + "负责。"],
            ["提问方", "哪天截止？"],
            ["答复方", "截止时间是" + date + "。"],
        ]
        claim = owner + "负责" + task + "。"
        for side in (0, 1):
            yield dict(
                key=f"evidence/contrast/{i}/{side}",
                turns=turns,
                refs=[2],
                claim=claim + ("截止时间是" + date + "。" if side else ""),
            )


def extra():
    return [*anchor_typeread.contrasts(), *traps()]


def prompt(row, reverse):
    tags = OUTCOMES[::-1] if reverse else OUTCOMES
    return (
        cross_reader.PROMPT
        + "\n"
        + RULE
        + "\n"
        + input_text(row)
        + "\nA "
        + tags[0]
        + "\nB "
        + tags[1]
        + "\n哪一项判断正确？"
    )


def evaluate(root):
    with wire.study() as run:
        with run.session() as env:
            env.check()
        _, natural, _, probes, _ = run.slate()
    data = [*natural, *(x for _, _, x in probes), *extra()]
    with patch.multiple(exchange_second, HOME=wire.HOME, BATCH=3, prompt=prompt):
        exchange_second.solve(root, "context", data)
    with patch.multiple(exchange_second, HOME=wire.HOME, BATCH=3, prompt=cross_reader.prompt):
        exchange_second.solve(root, "traps", extra())


def collect():
    original = wire.restore()
    full = [*original, *extra()]
    recorded = []
    for name, items in (("context", full), ("traps", extra())):
        data = load(wire.HOME / (name + "-review/result.json"))
        require(
            data["calls"] == 2 * len(items)
            and [i for i, _, _ in data["rows"]] == [v["key"] for v in items],
            "unmatched context comparison",
        )
        recorded.append(
            dict(
                cost={k: v for k, v in data.items() if k != "rows"},
                codes=codes([(left, right) for _, left, right in data["rows"]], THRESHOLD),
            )
        )
    save(
        TABLE,
        dict(
            grade=sha(wire.GRADE.read_bytes()),
            original=sha(wire.SECOND.read_bytes()),
            extra=sha(canonical(extra())),
            limit=THRESHOLD,
            full=recorded[0],
            cited=recorded[1],
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--reader", type=Path)
    g.add_argument("--seal", action="store_true")
    a = p.parse_args()
    if a.reader:
        evaluate(a.reader)
    else:
        collect()
